(()=>{
'use strict';
const $=s=>document.querySelector(s),H={'X-Requested-With':'deteksi-jatuh','Content-Type':'application/json'};
const JUDUL='Pemantauan | Pemantau Jatuh',PER_HALAMAN=10;
const S={jalan:false,tingkatLalu:0,sesiHabis:false,gagal:0,halaman:0,adaLagi:false,sigEvents:'',calDimuat:false,
  videoGalatAt:0,alarm:false,beep:null,notifSudah:false,statistikAt:0};

/* ---------- util ---------- */
const NAMA_JENIS={jatuh:'Alarm jatuh',dibatalkan:'Hampir alarm (dibatalkan)',simulasi:'Uji simulasi',terlewat:'Jatuh terlewat (dicatat manual)'};
function waktuIndah(w){const d=new Date(w);if(!w||isNaN(d.getTime()))return String(w||'').replace('T',' ');
  try{return d.toLocaleString('id-ID',{weekday:'long',day:'numeric',month:'long',year:'numeric',hour:'2-digit',minute:'2-digit'})}catch{return String(w).replace('T',' ')}}
function simpan(k,v){try{localStorage.setItem(k,v)}catch{}}
function baca(k){try{return localStorage.getItem(k)}catch{return null}}
function setTeks(el,t){if(el.textContent!==t)el.textContent=t}
let notifTimer=null;
function pesan(t,tipe){const n=$('#notice');n.dataset.tipe=tipe||'';n.textContent=t;clearTimeout(notifTimer);
  notifTimer=setTimeout(()=>{n.textContent='';n.dataset.tipe=''},tipe==='error'?15000:9000)}
$('#notice').addEventListener('click',()=>{clearTimeout(notifTimer);const n=$('#notice');n.textContent='';n.dataset.tipe=''});
class SesiBerakhir extends Error{}
async function api(url,method='GET',body){
  const o={method,headers:H,credentials:'same-origin'};if(body!==undefined)o.body=JSON.stringify(body);
  const r=await fetch(url,o);
  if(r.status===401){sesiHabis();throw new SesiBerakhir('Sesi berakhir. Silakan masuk kembali.')}
  const d=await r.json().catch(()=>({}));
  if(!r.ok){const det=d&&d.detail;throw Error(typeof det==='string'?det:'Permintaan gagal ('+r.status+')')}
  return d}
function sesiHabis(){
  if(S.sesiHabis)return;S.sesiHabis=true;berhentiBeep();
  const b=$('#status');b.textContent='SESI BERAKHIR';b.className='warn';
  setTeks($('#detail'),'Anda akan dialihkan ke halaman masuk.');pesan('Sesi berakhir. Mengalihkan ke halaman masuk…','error');
  setTimeout(()=>{location.href='/akun'},1500)}
function galat(e){if(!(e instanceof SesiBerakhir))pesan(e.message||'Terjadi kesalahan','error')}

/* ---------- dialog konfirmasi (pengganti confirm() yang memblokir) ---------- */
function konfirmasi(judul,isi,ya){
  const d=$('#konfirmasi');
  if(!d||typeof d.showModal!=='function')return Promise.resolve(window.confirm(isi));
  $('#konf-judul').textContent=judul;$('#konf-isi').textContent=isi;$('#konf-ya').textContent=ya||'Ya, lanjutkan';
  return new Promise(res=>{
    d.addEventListener('close',()=>res(d.returnValue==='ya'),{once:true});
    d.returnValue='batal';d.showModal()})}

/* ---------- alarm suara, notifikasi, judul tab ---------- */
let ctx=null;
function ctxSiap(){if(!ctx){const A=window.AudioContext||window.webkitAudioContext;if(!A)return null;ctx=new A();ctx.onstatechange=infoAlarm}return ctx}
function bunyi(){
  const c=ctx;if(!c||c.state!=='running')return;const t=c.currentTime;
  for(let i=0;i<3;i++){const o=c.createOscillator(),g=c.createGain(),m=t+i*.26;
    o.type='square';o.frequency.value=i%2?660:880;
    g.gain.setValueAtTime(.0001,m);g.gain.exponentialRampToValueAtTime(.25,m+.02);g.gain.exponentialRampToValueAtTime(.0001,m+.22);
    o.connect(g);g.connect(c.destination);o.start(m);o.stop(m+.24)}}
function mulaiBeep(){if(S.alarm&&!S.beep){bunyi();S.beep=setInterval(bunyi,1800)}}
function berhentiBeep(){if(S.beep){clearInterval(S.beep);S.beep=null}}
function infoAlarm(){
  const t=$('#alarm-toggle'),i=$('#alarm-info');
  t.setAttribute('aria-pressed',String(S.alarm));t.textContent='Bunyi alarm: '+(S.alarm?'HIDUP':'MATI');
  let ket='';
  if(S.alarm){
    if(!ctx||ctx.state!=='running')ket='Alarm suara dihidupkan, tetapi browser menangguhkan audio. Klik atau ketuk di mana saja pada halaman untuk mengaktifkannya.';
    else ket='Alarm suara aktif. Biarkan tab ini terbuka dan volume perangkat menyala.';
  }else ket='Alarm suara mati. Hidupkan agar ada bunyi saat jatuh terdeteksi.';
  if('Notification' in window){
    const p=Notification.permission;
    $('#notif-toggle').hidden=p==='granted';
    if(p==='denied')ket+=' Notifikasi browser diblokir di pengaturan situs.';
    else if(p==='granted')ket+=' Notifikasi browser aktif.';
  }else $('#notif-toggle').hidden=true;
  setTeks(i,ket)}
function bangunkanAudio(){if(S.alarm){const c=ctxSiap();if(c&&c.state==='suspended')c.resume().then(infoAlarm,infoAlarm)}}
['pointerdown','keydown'].forEach(ev=>document.addEventListener(ev,bangunkanAudio,{passive:true}));
$('#alarm-toggle').onclick=async()=>{
  S.alarm=!S.alarm;simpan('alarm',S.alarm?'1':'0');
  if(S.alarm){const c=ctxSiap();if(c){try{await c.resume()}catch{}bunyi()}if(S.tingkatLalu===2)mulaiBeep()}
  else berhentiBeep();
  infoAlarm()};
$('#notif-toggle').onclick=async()=>{
  if(!('Notification' in window))return;
  try{await Notification.requestPermission()}catch{}
  infoAlarm()};
function judulTab(t){document.title=t===2?'⚠ JATUH! | Pemantau Jatuh':t===1?'Waspada | Pemantau Jatuh':JUDUL}
function notifJatuh(s){
  if(!('Notification' in window)||Notification.permission!=='granted')return;
  try{new Notification('JATUH TERDETEKSI',{body:(s.lokasi?s.lokasi+': ':'')+(s.teks||'Periksa kondisi segera.'),tag:'jatuh',requireInteraction:true})}catch{}}

/* ---------- status ---------- */
function renderOrang(list){
  const ul=$('#orang');
  if(!list||!list.length){ul.replaceChildren();const li=document.createElement('li');li.textContent='Tidak ada orang terdeteksi.';ul.append(li);return}
  const frag=document.createDocumentFragment();
  for(const o of list){
    const li=document.createElement('li');
    const bag=['Orang '+o.id+': '+(o.pesan||o.status||'-')];
    if(!o.terlihat)bag.push('tidak terlihat');
    else{if(o.postur)bag.push(o.postur.toLowerCase());if(o.sudut!=null)bag.push('sudut '+o.sudut+'°')}
    if(o.sisa_timer>0)bag.push('timer '+o.sisa_timer+' dtk');
    li.textContent=bag.join(' · ');frag.append(li)}
  ul.replaceChildren(frag)}
function status(s){
  S.gagal=0;S.jalan=!!s.jalan;
  const b=$('#status');let label='TIDAK MEMANTAU',kelas='',tingkat=0;
  if(!s.jalan){label='MESIN BERHENTI'}
  else if(s.kalibrasi&&s.kalibrasi.aktif){label='KALIBRASI';kelas='warn'}
  else if(s.memantau){label=s.teks||'MEMANTAU';tingkat=s.tingkat||0;kelas=tingkat===2?'bad':tingkat===1?'warn':'ok'}
  else{label='MESIN AKTIF, KAMERA BELUM SIAP';kelas='warn'}
  setTeks(b,label);if(b.className!==kelas)b.className=kelas;
  const peringatan=(s.peringatan||[]).join(' ');
  setTeks($('#detail'),peringatan||s.pesan_sistem||(s.jalan?s.kamera:(s.kamera_tersimpan?'Kamera tersimpan. Tekan Mulai pemantauan.':'Belum ada kamera. Atur di halaman Akun & perangkat.'))||'Status mesin diperbarui.');
  if(tingkat===2)setTeks($('#detail'),'Segera periksa kondisi orang di lokasi. Jika perlu, hubungi keluarga atau layanan darurat. Setelah aman, tekan Reset status.');
  else if(tingkat===1)setTeks($('#detail'),'Sistem sedang memastikan apakah orang tersebut bangkit kembali. Bersiap untuk memeriksa.');
  setTeks($('#camera'),'Kamera: '+(s.kamera||(s.kamera_tersimpan?'tersimpan, belum dijalankan':'belum terhubung')));
  setTeks($('#fps'),'Kecepatan gambar: '+(s.fps||0)+' per detik');
  setTeks($('#telegram'),'Notifikasi Telegram: '+(s.telegram?'aktif':'belum diatur'));
  setTeks($('#system'),'Mesin pemantauan: '+(s.jalan?'berjalan':'berhenti'));
  renderOrang(s.jalan?s.orang:[]);
  const sk=$('#skeleton');sk.disabled=!s.jalan;if(s.jalan&&typeof s.skeleton==='boolean'&&document.activeElement!==sk)sk.checked=s.skeleton;
  $('#start').disabled=!!s.jalan;$('#stop').disabled=!s.jalan;
  for(const id of ['#reset','#sim','#missed','#cal-start'])$(id).disabled=!s.jalan;
  const k=s.kalibrasi||{};
  $('#cal-stop').disabled=!(s.jalan&&k.aktif);
  setTeks($('#cal-info'),k.aktif?'Kalibrasi berlangsung: '+Math.ceil(k.sisa)+' detik, '+k.sampel+' sampel. Bergeraklah normal di depan kamera.':(k.ada_hasil?'Hasil kalibrasi tersedia.':'Kalibrasi belum berjalan.'));
  if(k.ada_hasil&&!k.aktif){if(!S.calDimuat)muatHasilKal()}else{S.calDimuat=false;$('#cal-hasil').replaceChildren();$('#cal-apply').disabled=true}
  // video
  const v=$('#video');
  if(s.jalan){if(v.dataset.active!=='1'&&Date.now()-S.videoGalatAt>3000){v.alt='Stream kamera langsung';v.src='/api/monitor/stream.mjpg';v.dataset.active='1'}}
  else{v.removeAttribute('src');v.dataset.active='0';v.alt='Stream kamera belum aktif'}
  // peringatan jatuh
  if(tingkat===2&&S.tingkatLalu!==2){mulaiBeep();notifJatuh(s)}
  if(tingkat!==2&&S.tingkatLalu===2)berhentiBeep();
  if(tingkat!==S.tingkatLalu)judulTab(tingkat);
  S.tingkatLalu=tingkat}
async function poll(){
  try{status(await api('/api/monitor/status'))}
  catch(e){
    if(e instanceof SesiBerakhir)return;
    S.gagal++;const b=$('#status');b.textContent='SERVER TIDAK TERHUBUNG';b.className='bad';
    setTeks($('#detail'),'Tidak dapat menghubungi server. Pemantauan di layar ini TIDAK aktif. Mencoba lagi…');
    if(S.tingkatLalu!==0){berhentiBeep();S.tingkatLalu=0;judulTab(0)}
    document.title='⚠ Terputus | Pemantau Jatuh'}}
async function loop(){
  if(S.sesiHabis)return;
  await poll();
  if(Date.now()-S.statistikAt>30000)statistik();
  setTimeout(loop,Math.min(1500*(1+S.gagal),10000))}
$('#video').addEventListener('error',()=>{
  const v=$('#video');if(v.dataset.active!=='1')return;
  v.dataset.active='0';v.removeAttribute('src');S.videoGalatAt=Date.now();v.alt='Stream terputus, mencoba menyambung kembali';
  setTeks($('#video-info'),'Stream video terputus atau penuh (maksimal 4 penonton per akun). Mencoba menyambung kembali…')});
$('#video').addEventListener('load',()=>setTeks($('#video-info'),''));

/* ---------- statistik ---------- */
async function statistik(){
  S.statistikAt=Date.now();
  try{
    const d=await api('/api/monitor/statistik');const w=$('#stat');
    if(!d||d.alarm===undefined){w.textContent='Belum ada data.';return}
    const pct=x=>x==null?'belum cukup data':Math.round(x*100)+'%';
    const baris=[['Alarm jatuh',d.alarm],['Dikonfirmasi benar',d.benar],['Alarm salah',d.salah],['Belum dinilai',d.belum_dinilai],
      ['Jatuh terlewat (dicatat)',d.terlewat],['Dibatalkan otomatis',d.dibatalkan],['Simulasi',d.simulasi],
      ['Ketepatan alarm',pct(d.presisi)],['Jatuh yang berhasil terdeteksi (batas atas)',pct(d.recall_batas_atas)]];
    const dl=document.createElement('dl');dl.className='stat';
    for(const [k,v] of baris){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=k;dd.textContent=String(v);dl.append(dt,dd)}
    const p=document.createElement('p');p.className='catatan';p.textContent=d.catatan||'';
    w.replaceChildren(dl,p)
  }catch(e){if(!(e instanceof SesiBerakhir))$('#stat').textContent=e.message}}

/* ---------- riwayat kejadian ---------- */
function filterQuery(){
  const q=new URLSearchParams({limit:String(PER_HALAMAN+1),offset:String(S.halaman*PER_HALAMAN)});
  const j=$('#f-jenis').value,l=$('#f-label').value;if(j)q.set('jenis',j);if(l)q.set('label',l);return q}
async function events(paksa){
  if(S.sesiHabis)return;
  if(!paksa&&$('#konfirmasi').open)return;
  try{
    const rows=await api('/api/monitor/kejadian?'+filterQuery());
    S.adaLagi=rows.length>PER_HALAMAN;const tampil=rows.slice(0,PER_HALAMAN);
    if(!tampil.length&&S.halaman>0){S.halaman--;return events(true)}
    const sig=JSON.stringify([S.halaman,tampil]);
    $('#prev').disabled=S.halaman===0;$('#next').disabled=!S.adaLagi;
    setTeks($('#hal'),'Halaman '+(S.halaman+1));
    if(sig===S.sigEvents&&!paksa)return;   // tidak menggambar ulang bila data sama (menjaga fokus keyboard)
    S.sigEvents=sig;
    const w=$('#events');w.replaceChildren();
    if(!tampil.length){w.textContent='Belum ada kejadian'+($('#f-jenis').value||$('#f-label').value?' yang cocok dengan filter.':'.');return}
    for(const e of tampil)w.append(kartuKejadian(e))
  }catch(e){if(!(e instanceof SesiBerakhir))$('#events').textContent=e.message}}
function kartuKejadian(e){
  const box=document.createElement('article');box.className='event';if(!e.foto_url)box.classList.add('tanpa-foto');
  if(e.foto_url){const link=document.createElement('a');link.className='event-media';link.href=e.foto_url;link.target='_blank';link.rel='noopener';link.setAttribute('aria-label','Buka foto bukti kejadian #'+e.id);const im=document.createElement('img');im.src=e.foto_url;im.alt='Foto bukti kejadian #'+e.id;im.loading='lazy';im.width=400;im.height=300;link.append(im);box.append(link)}
  const info=document.createElement('div');info.className='event-info';
  const title=document.createElement('b');title.className='event-title';title.textContent=(NAMA_JENIS[e.jenis]||e.jenis||'Kejadian')+' #'+e.id;
  const when=document.createElement('div');when.className='muted';when.textContent=waktuIndah(e.waktu);
  const msg=document.createElement('p');msg.className='event-message';msg.textContent=e.pesan||'Tidak ada keterangan tambahan.';
  const meta=document.createElement('div');meta.className='event-meta';
  if(e.label){const badge=document.createElement('span');badge.className='lencana '+e.label;badge.textContent=e.label==='benar'?'Dinilai benar':e.label==='salah'?'Dinilai alarm salah':e.label;meta.append(badge)}
  if(e.ditangani_waktu){const handled=document.createElement('span');handled.className='event-status';handled.textContent='Sudah ditangani';meta.append(handled)}
  if(e.jenis==='jatuh'&&!e.notif_terkirim){const warning=document.createElement('span');warning.className='event-warning';warning.textContent='Notifikasi tidak terkirim';meta.append(warning)}
  info.append(title,when,msg,meta);
  const c=document.createElement('div');c.className='actions';
  const btn=(label,aria,fn,kelas)=>{const b=document.createElement('button');b.type='button';b.textContent=label;b.setAttribute('aria-label',aria+' (kejadian #'+e.id+')');if(kelas)b.className=kelas;b.onclick=fn;c.append(b)};
  const aksiEv=(url,m,b)=>api(url,m,b).then(()=>{events(true);statistik()}).catch(galat);
  if(e.jenis==='jatuh'||e.jenis==='dibatalkan'){
    btn('Tandai benar','Tandai alarm benar',()=>aksiEv('/api/monitor/kejadian/'+e.id+'/label','POST',{label:'benar'}));
    btn('Alarm salah','Tandai alarm salah',()=>aksiEv('/api/monitor/kejadian/'+e.id+'/label','POST',{label:'salah'}))}
  if(e.jenis==='jatuh'&&!e.ditangani_waktu)btn('Sudah ditangani','Tandai sudah ditangani',()=>aksiEv('/api/monitor/kejadian/'+e.id+'/ditangani','POST',{}));
  btn('Hapus','Hapus kejadian',async()=>{if(await konfirmasi('Hapus kejadian?','Kejadian #'+e.id+' beserta foto buktinya akan dihapus permanen.','Ya, hapus'))aksiEv('/api/monitor/kejadian/'+e.id,'DELETE',{})},'bahaya');
  box.append(info,c);return box}
$('#f-jenis').onchange=$('#f-label').onchange=()=>{S.halaman=0;events(true)};
$('#prev').onclick=()=>{if(S.halaman>0){S.halaman--;events(true)}};
$('#next').onclick=()=>{if(S.adaLagi){S.halaman++;events(true)}};
$('#reload').onclick=()=>{events(true);statistik()};

/* ---------- aksi mesin ---------- */
async function action(url,sukses){try{await api(url,'POST',{});pesan(sukses||'Perintah berhasil diproses.');await poll();await events(true);statistik()}catch(e){galat(e)}}
$('#start').onclick=()=>action('/api/monitor/mulai','Pemantauan dimulai.');
$('#stop').onclick=async()=>{if(await konfirmasi('Hentikan pemantauan?','Selama dihentikan, sistem TIDAK akan mendeteksi jatuh dan tidak ada notifikasi yang dikirim.','Ya, hentikan'))action('/api/monitor/berhenti','Pemantauan dihentikan.')};
$('#reset').onclick=()=>action('/api/monitor/reset','Status direset.');
$('#sim').onclick=()=>action('/api/monitor/simulasi','Simulasi jatuh dikirim.');
$('#missed').onclick=async()=>{if(await konfirmasi('Catat jatuh terlewat?','Catat kejadian jatuh nyata yang tidak terdeteksi sistem. Data ini dipakai untuk menghitung recall.','Ya, catat'))action('/api/monitor/catat-terlewat','Jatuh terlewat dicatat.')};
$('#skeleton').onchange=async e=>{const el=e.target;try{await api('/api/monitor/skeleton','POST',{nilai:el.checked})}catch(x){el.checked=!el.checked;galat(x)}};
$('#logout').onclick=async()=>{try{await api('/api/akun/keluar','POST',{})}catch(e){if(!(e instanceof SesiBerakhir)){galat(e);return}}location.href='/akun'};

/* ---------- kalibrasi ---------- */
async function muatHasilKal(){
  S.calDimuat=true;
  try{
    const h=await api('/api/monitor/kalibrasi/hasil');const w=$('#cal-hasil');w.replaceChildren();
    if(!h||h.ok===undefined){$('#cal-apply').disabled=true;return}
    if(!h.ok){const p=document.createElement('p');p.setAttribute('role','alert');p.className='galat';p.textContent=h.galat||'Kalibrasi gagal.';w.append(p);$('#cal-apply').disabled=true;return}
    const tb=document.createElement('table');tb.className='tabel';
    const cap=document.createElement('caption');cap.textContent='Usulan parameter ('+h.n+' sampel, '+h.durasi+' detik)';tb.append(cap);
    const hd=tb.createTHead().insertRow();for(const t of ['Parameter','Sekarang','Usulan'])hd.append(Object.assign(document.createElement('th'),{textContent:t,scope:'col'}));
    const tbd=tb.createTBody();
    for(const k of Object.keys(h.usulan||{})){const r=tbd.insertRow();r.insertCell().textContent=k;r.insertCell().textContent=String(h.saat_ini[k]);const c=r.insertCell();c.textContent=String(h.usulan[k]);if((h.perubahan||[]).includes(k))c.className='beda'}
    w.append(tb);
    if(h.peringatan&&h.peringatan.length){const ul=document.createElement('ul');ul.className='peringatan';for(const t of h.peringatan){const li=document.createElement('li');li.textContent=t;ul.append(li)}w.append(ul)}
    $('#cal-apply').disabled=false
  }catch(e){S.calDimuat=false;galat(e)}}
$('#cal-start').onclick=async()=>{try{await api('/api/monitor/kalibrasi/mulai','POST',{durasi:30});S.calDimuat=false;pesan('Kalibrasi dimulai. Bergeraklah normal selama 30 detik.');poll()}catch(e){galat(e)}};
$('#cal-stop').onclick=()=>action('/api/monitor/kalibrasi/batal','Kalibrasi dibatalkan.');
$('#cal-apply').onclick=async()=>{
  if(!await konfirmasi('Terapkan hasil kalibrasi?','Parameter deteksi akun ini akan diganti dengan usulan. Uji ulang dengan simulasi jatuh setelahnya.','Ya, terapkan'))return;
  try{await api('/api/monitor/kalibrasi/terapkan','POST',{});await muatParameter();pesan('Hasil kalibrasi diterapkan.')}catch(e){galat(e)}};

/* ---------- parameter ---------- */
async function muatParameter(){
  try{
    const data=await api('/api/monitor/pengaturan');const w=$('#params');w.replaceChildren();let group='';
    for(const p of data){
      if(p.kelompok!==group){group=p.kelompok;const h=document.createElement('h3');h.textContent=group;w.append(h)}
      const id='p-'+p.kunci,row=document.createElement('div');
      const label=document.createElement('label');label.htmlFor=id;label.textContent=p.label;
      const input=document.createElement('input');input.type='range';input.id=id;input.min=p.min;input.max=p.maks;input.step=p.langkah;input.value=p.nilai;input.dataset.key=p.kunci;
      const out=document.createElement('output');out.htmlFor=id;out.textContent=p.nilai+' '+p.satuan;
      input.oninput=()=>{out.textContent=input.value+' '+p.satuan};
      row.append(label,input,out);
      if(p.desk){const d=document.createElement('small');d.id=id+'-d';d.className='desk';d.textContent=p.desk+(p.bawaan!==undefined?' (bawaan: '+p.bawaan+' '+p.satuan+')':'');input.setAttribute('aria-describedby',d.id);row.append(d)}
      w.append(row)}
  }catch(e){if(!(e instanceof SesiBerakhir))$('#params').textContent=e.message}}
$('#saveparams').onclick=async()=>{try{const nilai={};document.querySelectorAll('#params input[data-key]').forEach(x=>nilai[x.dataset.key]=Number(x.value));await api('/api/monitor/pengaturan','POST',{nilai});pesan('Parameter deteksi akun tersimpan.')}catch(e){galat(e)}};
$('#resetparams').onclick=async()=>{
  if(!await konfirmasi('Kembalikan parameter?','Semua parameter deteksi akun ini dikembalikan ke nilai bawaan.','Ya, kembalikan'))return;
  try{await api('/api/monitor/pengaturan/reset','POST',{});await muatParameter();pesan('Parameter dikembalikan ke bawaan.')}catch(e){galat(e)}};

/* ---------- mulai ---------- */
S.alarm=baca('alarm')!=='0';infoAlarm();judulTab(0);
loop();events(true);statistik();muatParameter();
setInterval(()=>events(false),10000);
})();
