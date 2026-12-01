const $=s=>document.querySelector(s);
function h(t,p,...k){const e=document.createElement(t);for(const [a,v] of Object.entries(p||{})){if(a==='on')for(const [n,f] of Object.entries(v))e.addEventListener(n,f);else if(a==='class')e.className=v;else if(v!==null&&v!==undefined&&v!==false)e.setAttribute(a,v===true?'':v)}for(const c of k.flat())if(c!=null)e.append(c);return e}
function toast(t){const e=$('#toast');e.textContent=t;e.style.display='block';clearTimeout(toast.t);toast.t=setTimeout(()=>e.style.display='none',9000)}
$('#toast').addEventListener('click',()=>{clearTimeout(toast.t);$('#toast').style.display='none'});
function konfirmasi(judul,isi){
  const d=$('#konfirmasi');
  if(!d||typeof d.showModal!=='function')return Promise.resolve(window.confirm(isi));
  $('#konf-judul').textContent=judul;$('#konf-isi').textContent=isi;
  return new Promise(res=>{d.addEventListener('close',()=>res(d.returnValue==='ya'),{once:true});d.returnValue='batal';d.showModal()})}
async function api(url,opt={}){
  const o={method:opt.method||'GET',headers:{'X-Requested-With':'deteksi-jatuh'}};
  if(opt.body!==undefined){o.headers['Content-Type']='application/json';o.body=JSON.stringify(opt.body)}
  const r=await fetch(url,o);
  if(r.status===401){location.reload();throw new Error('sesi habis')}
  const d=await r.json().catch(()=>({}));
  if(!r.ok){const m=typeof d.detail==='string'?d.detail:'Permintaan gagal';toast(m);throw new Error(m)}
  return d}
const aksi=(url,pesan,body)=>api(url,{method:'POST',body}).then(d=>{if(pesan)toast(pesan);return d}).catch(()=>{});

/* ---- status, banner, alarm ---- */
let tingkatLalu=0,bunyiTimer=null,ctx=null;
function siapAudio(){try{ctx=ctx||new (window.AudioContext||window.webkitAudioContext)();if(ctx.state==='suspended')ctx.resume().then(cekAudio,cekAudio)}catch(e){}cekAudio()}
function cekAudio(){const i=$('#audio-info');if(!i)return;
  const mati=$('#suara').checked&&(!ctx||ctx.state!=='running');
  i.textContent=mati?'Suara diblokir browser. Klik halaman ini sekali agar alarm bisa berbunyi.':''}
['pointerdown','keydown'].forEach(ev=>document.addEventListener(ev,siapAudio,{passive:true}));
$('#suara').addEventListener('change',siapAudio);
function bip(){try{if(!ctx||ctx.state!=='running'){siapAudio();if(!ctx||ctx.state!=='running')return}
  const o=ctx.createOscillator(),g=ctx.createGain();
  o.type='square';o.frequency.value=880;g.gain.value=.15;o.connect(g);g.connect(ctx.destination);o.start();o.stop(ctx.currentTime+.35)}catch(e){}}
function atur(tingkat){
  if(tingkat===2&&$('#suara').checked){if(!bunyiTimer){bip();bunyiTimer=setInterval(bip,1500)}}
  else if(bunyiTimer){clearInterval(bunyiTimer);bunyiTimer=null}
  if(tingkat===2&&tingkatLalu!==2){document.title='JATUH! Pemantau Jatuh';
    if('Notification' in window&&Notification.permission==='granted')new Notification('JATUH TERDETEKSI',{body:$('#lokasi').textContent})}
  if(tingkat!==2)document.title='Pemantau Jatuh';
  tingkatLalu=tingkat}
function render(s){
  $('#lokasi').textContent=s.lokasi||'';
  const b=$('#banner');let kelas='mati',teks='TIDAK MEMANTAU',ket=s.pesan_sistem||s.kamera||'';
  if(s.kalibrasi&&s.kalibrasi.aktif){teks='KALIBRASI';ket=`${Math.ceil(s.kalibrasi.sisa)} detik lagi. Alarm dimatikan sementara.`}
  else if(s.memantau){kelas='t'+s.tingkat;teks=s.teks;ket=s.tingkat===2?'Segera cek kondisi di lokasi.':(s.tingkat===1?'Memvalidasi: apakah orang bangkit?':`Kamera: ${s.kamera}. ${s.fps} FPS`)}
  else ket=(s.pesan_sistem||s.kamera||'Tidak ada data dari mesin')+'. Jatuh TIDAK akan terdeteksi sampai pulih.';
  if(b.className!==kelas)b.className=kelas;if($('#b-teks').textContent!==teks)$('#b-teks').textContent=teks;$('#b-ket').textContent=ket;
  const p=$('#peringatan');p.style.display=(s.peringatan&&s.peringatan.length)?'block':'none';p.textContent=(s.peringatan||[]).join(' | ');
  atur(s.memantau?s.tingkat:0);
  const o=$('#orang');o.replaceChildren();
  if(!s.orang.length)o.append(h('p',{class:'kosong'},'Belum ada orang terlihat.'));
  for(const x of s.orang)o.append(h('div',{class:'orang t'+x.tingkat},h('b',null,`Orang #${x.id}: ${x.status}`),
    h('small',null,x.terlihat?`${x.postur}, sudut ${x.sudut} derajat, turun ${x.turun}, gerak ${x.gerak}`:'tidak terlihat sesaat'),
    x.sisa_timer>0?h('small',null,`Timer diam: ${x.sisa_timer} detik`):null));
  const k=s.kalibrasi;if(k){$('#k-batal').style.display=k.aktif?'':'none';$('#k-mulai').disabled=k.aktif;
    if(k.aktif)$('#k-status').textContent=`Merekam: ${Math.ceil(k.sisa)} detik lagi, ${k.sampel} sampel.`;
    else if(k.ada_hasil&&!kalLihat){kalLihat=true;muatKalibrasi()}}
  $('#ket-video').textContent=s.telegram?'Notifikasi Telegram aktif.':'Telegram belum diisi: alarm hanya muncul di sini dan di log.'}
let kalLihat=false;
let gagalBeruntun=0;
async function poll(){try{render(await api('/api/status'));gagalBeruntun=0}catch(e){
  gagalBeruntun++;
  $('#banner').className='mati';$('#b-teks').textContent='TIDAK TERHUBUNG';$('#b-ket').textContent='Server tidak terjangkau. Jatuh tidak terpantau.';atur(0);
  document.title='Terputus | Pemantau Jatuh'}}
(async function loopStatus(){await poll();setTimeout(loopStatus,Math.min(1000*(1+gagalBeruntun),8000))})();
$('#video').addEventListener('error',()=>{setTimeout(()=>{$('#video').src='/stream.mjpg?t='+Date.now()},3000)});

/* ---- tab ---- */
const TABS=[...document.querySelectorAll('nav button[role=tab]')];
function pilihTab(b,fokus){
  TABS.forEach(x=>{const on=x===b;x.setAttribute('aria-selected',String(on));x.tabIndex=on?0:-1});
  document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('on',t.id==='tab-'+b.dataset.tab));
  if(fokus)b.focus();
  if(b.dataset.tab==='riwayat')muatRiwayat(true);if(b.dataset.tab==='pengaturan')muatParam();if(b.dataset.tab==='data')muatStat()}
TABS.forEach(b=>{
  b.id='tabbtn-'+b.dataset.tab;b.setAttribute('aria-controls','tab-'+b.dataset.tab);
  const panel=$('#tab-'+b.dataset.tab);panel.setAttribute('role','tabpanel');panel.setAttribute('aria-labelledby',b.id);
  b.tabIndex=b.getAttribute('aria-selected')==='true'?0:-1;
  b.addEventListener('click',()=>pilihTab(b,false));
  b.addEventListener('keydown',ev=>{
    const i=TABS.indexOf(b);let n=null;
    if(ev.key==='ArrowRight')n=TABS[(i+1)%TABS.length];
    else if(ev.key==='ArrowLeft')n=TABS[(i-1+TABS.length)%TABS.length];
    else if(ev.key==='Home')n=TABS[0];else if(ev.key==='End')n=TABS[TABS.length-1];
    if(n){ev.preventDefault();pilihTab(n,true)}})});

/* ---- tindakan ---- */
$('#a-reset').onclick=()=>aksi('/api/reset','Status direset');
$('#a-terlewat').onclick=async()=>{if(await konfirmasi('Catat jatuh terlewat?','Catat bahwa baru saja terjadi jatuh nyata yang tidak terdeteksi?'))aksi('/api/catat-terlewat','Tercatat. Beri tanda di tab Riwayat bila perlu.')};
$('#a-simulasi').onclick=()=>aksi('/api/simulasi','Simulasi jatuh dikirim');
$('#a-telegram').onclick=()=>aksi('/api/tes-telegram','Pesan tes dikirim');
$('#a-rangka').onchange=e=>aksi('/api/skeleton',null,{nilai:e.target.checked});
$('#keluar').onclick=()=>api('/api/keluar',{method:'POST'}).then(()=>location.reload());
if('Notification' in window&&Notification.permission==='default')document.addEventListener('click',()=>Notification.requestPermission(),{once:true});

/* ---- riwayat ---- */
const NAMA_JENIS={jatuh:'Alarm jatuh',simulasi:'Simulasi',dibatalkan:'Hampir alarm',terlewat:'Jatuh terlewat'};
let halaman=0;const UKURAN=20;
async function muatRiwayat(baru){
  if(baru){halaman=0;$('#daftar').replaceChildren()}
  const q=new URLSearchParams({limit:UKURAN,offset:halaman*UKURAN,jenis:$('#f-jenis').value,label:$('#f-label').value});
  const rows=await api('/api/kejadian?'+q);
  if(baru&&!rows.length)$('#daftar').append(h('p',{class:'kosong'},'Belum ada kejadian yang cocok.'));
  for(const e of rows)$('#daftar').append(baris(e));
  $('#f-lagi').style.display=rows.length===UKURAN?'':'none'}
function baris(e){
  const foto=e.foto_url?h('a',{href:e.foto_url,target:'_blank',rel:'noopener','aria-label':'Buka foto bukti kejadian #'+e.id},h('img',{src:e.foto_url,alt:'Foto bukti kejadian #'+e.id,loading:'lazy'})):h('div',{class:'nofoto','aria-hidden':'true'});
  const lb=e.label?h('span',{class:'lencana '+e.label},e.label==='benar'?'Dinilai benar':'Dinilai alarm salah'):h('span',{class:'lencana'},'Belum dinilai');
  const meta=h('div',{class:'item-meta'},h('span',null,(e.waktu||'').replace('T',' ')),e.id_orang!=null?h('span',null,'Orang #'+e.id_orang):null,e.ditangani_waktu?h('span',null,'Ditangani '+e.ditangani_waktu.slice(11,16)):null,e.skor!=null?h('span',null,'Skor verifikasi '+e.skor.toFixed(2)):null,e.jenis==='jatuh'&&!e.notif_terkirim?h('span',{class:'event-warning'},'Notifikasi tidak terkirim'):null);
  const info=h('div',{class:'item-info'},h('div',{class:'item-title'},h('b',null,(NAMA_JENIS[e.jenis]||e.jenis||'Kejadian')+' #'+e.id),lb),meta,h('p',{class:'item-message'},e.pesan||'Tidak ada keterangan tambahan.'));
  const tombol=[];
  const nilai=l=>()=>aksi(`/api/kejadian/${e.id}/label`,'Penilaian disimpan.',{label:l}).then(()=>muatRiwayat(true));
  if(e.jenis==='jatuh'||e.jenis==='dibatalkan'){tombol.push(h('button',{on:{click:nilai('benar')}},'Tandai benar'),h('button',{on:{click:nilai('salah')}},'Alarm salah'))}
  if(e.jenis==='jatuh'&&!e.ditangani_waktu)tombol.push(h('button',{on:{click:()=>aksi(`/api/kejadian/${e.id}/ditangani`,'Kejadian ditandai sudah ditangani.').then(()=>muatRiwayat(true))}},'Sudah ditangani'));
  tombol.push(h('button',{class:'bahaya',on:{click:async()=>{if(await konfirmasi('Hapus kejadian?','Kejadian ini beserta foto buktinya akan dihapus permanen.'))api(`/api/kejadian/${e.id}`,{method:'DELETE'}).then(()=>muatRiwayat(true))}}},'Hapus'));
  return h('article',{class:'item'},foto,info,h('div',{class:'aksi'},tombol))}
$('#f-muat').onclick=()=>muatRiwayat(true);$('#f-jenis').onchange=$('#f-label').onchange=()=>muatRiwayat(true);
$('#f-lagi').onclick=()=>{halaman++;muatRiwayat(false)};

/* ---- pengaturan & kalibrasi ---- */
let spec=[];
async function muatParam(){
  spec=await api('/api/pengaturan');const w=$('#param');w.replaceChildren();let kel='';
  for(const s of spec){if(s.kelompok!==kel){kel=s.kelompok;w.append(h('h3',{style:'margin:14px 0 2px;font-size:.92rem'},kel))}
    const out=h('output',{id:'o-'+s.kunci},`${s.nilai} ${s.satuan}`);
    const r=h('input',{type:'range',id:'p-'+s.kunci,min:s.min,max:s.maks,step:s.langkah,value:s.nilai,'aria-label':s.label,
      on:{input:ev=>out.textContent=`${ev.target.value} ${s.satuan}`}});
    w.append(h('div',{class:'param'},h('label',{for:'p-'+s.kunci},s.label),h('div',{class:'kontrol'},r,out),
      h('small',null,`${s.desk} (bawaan ${s.bawaan})`)))}}
$('#p-simpan').onclick=async()=>{const n={};for(const s of spec)n[s.kunci]=parseFloat($('#p-'+s.kunci).value);
  await aksi('/api/pengaturan','Pengaturan tersimpan dan langsung berlaku',{nilai:n});muatParam()};
$('#p-reset').onclick=async()=>{if(await konfirmasi('Kembalikan ambang?','Kembalikan semua ambang ke nilai bawaan?')){await aksi('/api/pengaturan/reset','Dikembalikan ke bawaan');muatParam()}};
$('#k-mulai').onclick=()=>{kalLihat=false;$('#k-hasil').replaceChildren();aksi('/api/kalibrasi/mulai',null,{durasi:parseFloat($('#k-durasi').value)})};
$('#k-batal').onclick=()=>aksi('/api/kalibrasi/batal','Kalibrasi dibatalkan');
async function muatKalibrasi(){
  const r=await api('/api/kalibrasi/hasil'),w=$('#k-hasil');w.replaceChildren();
  if(!r.ok){$('#k-status').textContent=r.galat||'';return}
  $('#k-status').textContent=`Selesai: ${r.n} sampel.`;
  const t=h('table',null,h('tr',null,h('th',null,'Parameter'),h('th',null,'Sekarang'),h('th',null,'Usulan')));
  for(const k of Object.keys(r.usulan))t.append(h('tr',null,h('td',null,k),h('td',null,r.saat_ini[k]),h('td',null,h('b',null,r.usulan[k]))));
  w.append(t,h('ul',{class:'catatan'},r.peringatan.map(x=>h('li',null,x))),
    h('div',{class:'baris'},h('button',{class:'utama',on:{click:async()=>{await aksi('/api/kalibrasi/terapkan','Usulan diterapkan. Uji dengan simulasi.');muatParam();w.replaceChildren()}}},'Terapkan usulan')))}

/* ---- data ---- */
async function muatStat(){
  const s=await api('/api/statistik'),w=$('#stat');w.replaceChildren();
  const pct=v=>v==null?'belum ada data':Math.round(v*100)+'%';
  for(const [l,v] of [['Alarm jatuh',s.alarm],['Dinilai benar',s.benar],['Alarm salah',s.salah],['Belum dinilai',s.belum_dinilai],['Hampir alarm',s.dibatalkan],['Jatuh terlewat (manual)',s.terlewat],['Ketepatan alarm',pct(s.presisi)],['Jatuh yang berhasil terdeteksi (batas atas)',pct(s.recall_batas_atas)]])
    w.append(h('div',null,h('b',null,String(v)),l));
  $('#stat-cat').textContent=s.catatan+(s.siap_latih_verifier?' Data sudah cukup untuk melatih verifier.':' Data belum cukup untuk melatih verifier (butuh minimal 15 contoh benar dan 15 contoh salah/hampir alarm).')}
