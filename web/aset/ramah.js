/* ramah.js | pengaturan kenyamanan tampilan: ukuran huruf dan kontras tinggi.
   Dijalankan di <head> agar pilihan tersimpan langsung berlaku sebelum halaman digambar (tanpa kedip).
   Tanpa inline script/handler, sesuai CSP. Penyimpanan lokal bersifat opsional (try/catch). */
(function () {
  'use strict';
  var K_UKURAN = 'ramah_ukuran', K_KONTRAS = 'ramah_kontras';
  var DAFTAR = [['sedang', 'Sedang'], ['besar', 'Besar'], ['sangat-besar', 'Sangat besar']];
  var root = document.documentElement;

  function baca(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function simpan(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* diabaikan */ } }
  function sah(v) { return DAFTAR.some(function (d) { return d[0] === v; }); }

  var tersimpan = baca(K_UKURAN);
  var ukuran = sah(tersimpan) ? tersimpan : 'besar';   // bawaan besar: pengguna lansia tidak perlu mencari pengaturan
  var kontras = baca(K_KONTRAS) === '1' ||
    (baca(K_KONTRAS) === null && window.matchMedia && window.matchMedia('(prefers-contrast: more)').matches);

  function terapkan() {
    if (ukuran === 'sedang') root.removeAttribute('data-ukuran'); else root.setAttribute('data-ukuran', ukuran);
    if (kontras) root.setAttribute('data-kontras', 'tinggi'); else root.removeAttribute('data-kontras');
  }
  terapkan();

  function el(tag, atribut, teks) {
    var e = document.createElement(tag);
    for (var k in atribut) if (Object.prototype.hasOwnProperty.call(atribut, k)) e.setAttribute(k, atribut[k]);
    if (teks) e.textContent = teks;
    return e;
  }

  function bangun() {
    if (document.getElementById('ramah')) return;
    var bar = el('div', { id: 'ramah', class: 'ramah', role: 'group', 'aria-label': 'Kenyamanan tampilan' });
    var isi = el('div', { class: 'ramah-isi' });
    isi.appendChild(el('span', { class: 'ramah-judul', id: 'ramah-judul' }, 'Ukuran huruf:'));
    var grup = el('div', { class: 'ramah-grup', role: 'group', 'aria-labelledby': 'ramah-judul' });
    var tombolUkuran = DAFTAR.map(function (d) {
      var b = el('button', { type: 'button', 'data-ukuran': d[0], 'aria-pressed': 'false' }, d[1]);
      b.addEventListener('click', function () { ukuran = d[0]; simpan(K_UKURAN, ukuran); segarkan(); });
      grup.appendChild(b);
      return b;
    });
    isi.appendChild(grup);
    isi.appendChild(el('span', { class: 'ramah-jeda', 'aria-hidden': 'true' }));
    var tKontras = el('button', { type: 'button', id: 'ramah-kontras', 'aria-pressed': 'false' }, 'Kontras tinggi');
    tKontras.addEventListener('click', function () { kontras = !kontras; simpan(K_KONTRAS, kontras ? '1' : '0'); segarkan(); });
    isi.appendChild(tKontras);
    bar.appendChild(isi);

    function segarkan() {
      terapkan();
      tombolUkuran.forEach(function (b) { b.setAttribute('aria-pressed', String(b.getAttribute('data-ukuran') === ukuran)); });
      tKontras.setAttribute('aria-pressed', String(kontras));
    }
    segarkan();

    var lewati = document.querySelector('.skip-link');
    if (lewati && lewati.parentNode === document.body) document.body.insertBefore(bar, lewati.nextSibling);
    else document.body.insertBefore(bar, document.body.firstChild);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bangun); else bangun();
})();
