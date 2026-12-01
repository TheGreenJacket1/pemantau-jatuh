"""latih_verifier.py: melatih verifier dari kejadian yang sudah Anda beri label.

    python latih_verifier.py [--tanpa-dibatalkan] [--min 15]

Positif (1) = alarm yang dinilai 'benar' + jatuh 'terlewat' yang dicatat manual.
Negatif (0) = alarm dinilai 'salah' + kejadian 'dibatalkan' yang tidak Anda nilai 'benar'.
Simulasi tidak dipakai. Model disimpan ke models/verifier.joblib dan hanya menjadi PENANDA skor.

BATASAN JUJUR: data berasal dari satu ruangan dan satu kamera, jumlahnya kecil, dan jatuh nyata jarang.
Skor tidak bisa dipercaya untuk lokasi/sudut kamera lain. Notifikasi tidak pernah diblokir oleh skor ini.
"""
import config  # harus paling awal

import argparse
import sys
from datetime import datetime

import numpy as np

import fitur
from database import DB


def kumpulkan(db, pakai_dibatalkan=True):
    X, y, asal = [], [], []
    for e in db.semua_lengkap(("jatuh", "terlewat", "dibatalkan")):
        m = e.get("metrik") or {}
        if not m:
            continue
        if e["label"] == "benar":
            lbl = 1
        elif e["label"] == "salah" or (e["jenis"] == "dibatalkan" and pakai_dibatalkan):
            lbl = 0
        else:
            continue
        X.append(fitur.ke_vektor(m))
        y.append(lbl)
        asal.append(e["jenis"])
    return np.asarray(X, dtype=float), np.asarray(y, dtype=int), asal


def latih(X, y, minimal=15):
    """Kembalikan (model, info). Raise ValueError bila data belum cukup."""
    X = np.nan_to_num(np.asarray(X, dtype=float), nan=0.0, posinf=0.0, neginf=0.0)
    y = np.asarray(y, dtype=int)
    minimal = max(2, int(minimal))
    n_pos, n_neg = int((y == 1).sum()), int((y == 0).sum())
    if n_pos < minimal or n_neg < minimal:
        raise ValueError(f"Data belum cukup: {n_pos} contoh benar dan {n_neg} contoh salah/hampir alarm "
                         f"(minimal {minimal} masing-masing). Beri penilaian pada lebih banyak kejadian di tab Riwayat.")
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.model_selection import StratifiedKFold, cross_val_predict
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    def buat():
        return make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced", C=0.5, max_iter=1000))

    lipatan = max(2, min(5, n_pos, n_neg))
    prob = cross_val_predict(buat(), X, y, cv=StratifiedKFold(lipatan, shuffle=True, random_state=0),
                             method="predict_proba")[:, 1]
    auc = float(roc_auc_score(y, prob))
    # Ambang konservatif: tertinggi yang masih menangkap >= 95% kejadian benar pada validasi silang.
    pos = np.sort(prob[y == 1])
    ambang = float(pos[max(0, int(np.floor(0.05 * len(pos))))]) if len(pos) else 0.0
    spesifisitas = float(((prob < ambang) & (y == 0)).sum() / max(1, n_neg))
    model = buat().fit(X, y)
    info = {"n": int(len(y)), "n_pos": n_pos, "n_neg": n_neg, "auc_cv": round(auc, 3),
            "ambang_saran": round(ambang, 3), "alarm_palsu_tertandai": round(spesifisitas, 3),
            "tanggal": datetime.now().isoformat(timespec="seconds"), "folds": lipatan}
    return model, info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None, help="path ke file kejadian.db (bawaan: config.FILE_DB)")
    ap.add_argument("--out", default=None, help="path output model verifier .joblib")
    ap.add_argument("--tanpa-dibatalkan", action="store_true", help="jangan pakai kejadian 'dibatalkan' sebagai negatif")
    ap.add_argument("--min", type=int, default=15)
    a = ap.parse_args()
    db_path = a.db or config.FILE_DB
    out_path = a.out or config.FILE_VERIFIER
    db = DB(db_path)
    X, y, asal = kumpulkan(db, not a.tanpa_dibatalkan)
    db.tutup()
    try:
        model, info = latih(X, y, a.min)
    except ValueError as g:
        print(g)
        return 1
    info["pakai_dibatalkan"] = not a.tanpa_dibatalkan
    import joblib
    from pathlib import Path
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": model, "fitur": fitur.NAMA_FITUR, "info": info}, str(out_path))
    print(f"Verifier disimpan: {out_path}")
    print(f"Data: {info['n']} ({info['n_pos']} benar, {info['n_neg']} salah/hampir alarm), AUC validasi silang {info['auc_cv']}")
    print(f"Saran VERIFIER_AMBANG={info['ambang_saran']}: menangkap >=95% kejadian benar di validasi, "
          f"menandai {info['alarm_palsu_tertandai'] * 100:.0f}% alarm palsu.")
    if not a.tanpa_dibatalkan and "dibatalkan" in asal:
        print("Catatan metodologi: kejadian 'dibatalkan' direkam lebih singkat daripada 'jatuh', sehingga "
              "fitur 'durasi' dapat bias. Bila sudah cukup banyak alarm berlabel 'salah', latih ulang dengan --tanpa-dibatalkan.")
    print("Peringatan: estimasi ini dari data kecil satu lokasi. Jangan anggap berlaku di tempat lain. "
          "Notifikasi tetap dikirim apa pun skornya.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
