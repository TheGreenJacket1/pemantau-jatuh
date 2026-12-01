const $=s=>document.querySelector(s), H={'Content-Type':'application/json','X-Requested-With':'deteksi-jatuh'};
let mode='login', busy=false;
function pesan(el,msg,kind=''){el.textContent=msg;el.className='notice'+(kind?' '+kind:'')}
async function api(url,opt={}){const r=await fetch(url,{credentials:'same-origin',...opt,headers:{...H,...(opt.headers||{})}});let d={};try{d=await r.json()}catch{}if(!r.ok){const e=Error(d.detail||'Permintaan gagal ('+r.status+').');e.status=r.status;throw e}return d}
function tunggu(btn,v){btn.disabled=v}
function tanya(judul,isi,tombolYa='Hapus'){
  const dlg=$('#konfirmasi');
  if(typeof dlg.showModal!=='function')return Promise.resolve(window.confirm(isi));
  $('#konf-judul').textContent=judul;$('#konf-isi').textContent=isi;$('#konf-ya').textContent=tombolYa;
  dlg.returnValue='';dlg.showModal();
  return new Promise(res=>dlg.addEventListener('close',()=>{const v=dlg.returnValue==='ya';dlg.returnValue='';res(v)},{once:true}));
}
$('#toggle-pass').onclick=()=>{
  const inp=$('#password'),btn=$('#toggle-pass'),tampil=inp.type==='password';
  inp.type=tampil?'text':'password';
  btn.setAttribute('aria-pressed',String(tampil));
  btn.setAttribute('aria-label',tampil?'Sembunyikan kata sandi':'Tampilkan kata sandi');
  btn.textContent=tampil?'Sembunyikan':'Tampilkan';
};
function setMode(v){mode=v;$('#auth-title').textContent=v==='login'?'Masuk akun':'Buat akun';$('#auth-desc').textContent=v==='login'?'Masuk untuk mengatur kamera dan notifikasi.':'Buat akun untuk menyimpan pengaturan perangkat secara terpisah.';$('#email-wrap').hidden=v==='login';const petunjuk=$('#pw-h');if(petunjuk)petunjuk.textContent=v==='login'?'Masukkan kata sandi akun.':'Gunakan kata sandi minimal 12 karakter.';$('#email').required=v==='register';$('#password').autocomplete=v==='login'?'current-password':'new-password';$('#password').minLength=v==='login'?1:12;$('#auth-submit').textContent=v==='login'?'Masuk':'Daftar';$('#toggle-auth').textContent=v==='login'?'Buat akun':'Sudah punya akun? Masuk';pesan($('#auth-msg'),'');}
async function muat(){
  let u;
  try{u=await api('/api/akun/saya',{headers:{}})}
  catch(e){if(e.status===401){$('#auth').hidden=false;$('#settings').hidden=true;$('#logout').hidden=true;return}pesan($('#auth-msg'),'Tidak dapat memeriksa sesi akun karena server atau jaringan tidak merespons. Muat ulang halaman untuk mencoba lagi.','error');return}
  $('#auth').hidden=true;$('#settings').hidden=false;$('#logout').hidden=false;
  const w=$('#welcome');w.textContent='Akun: '+u.username+' ('+u.email+')';w.setAttribute('tabindex','-1');
  try{
    const c=await api('/api/akun/konfigurasi',{headers:{}});
    $('#camera-url').value=c.kamera_url||'';$('#camera-user').value=c.kamera_username||'';$('#camera-pass').value='';
    $('#camera-clear-pass').checked=false;$('#camera-clear-wrap').hidden=!c.kamera_password_tersimpan;
    pesan($('#camera-msg'),c.kamera_url?'Alamat kamera tersimpan. Password '+(c.kamera_password_tersimpan?'tersimpan':'belum diatur')+'.':'Belum ada konfigurasi kamera.');
    $('#telegram-token').value='';$('#telegram-chat').value=c.telegram_chat_id||'';
    pesan($('#telegram-msg'),c.telegram_token_tersimpan?'Token tersimpan terenkripsi. Chat ID: '+(c.telegram_chat_id||'—')+'.':'Belum ada konfigurasi Telegram.');
  }catch(e){
    const m='Gagal memuat konfigurasi: '+e.message+' Muat ulang halaman ini.';
    pesan($('#camera-msg'),m,'error');pesan($('#telegram-msg'),m,'error');
  }
}
$('#toggle-auth').onclick=()=>setMode(mode==='login'?'register':'login');
$('#auth-form').onsubmit=async e=>{e.preventDefault();if(busy)return;busy=true;tunggu($('#auth-submit'),true);try{const d={username:$('#username').value,password:$('#password').value};let url='/api/akun/masuk';if(mode==='register'){d.email=$('#email').value;url='/api/akun/daftar'}await api(url,{method:'POST',body:JSON.stringify(d)});await muat()}catch(x){pesan($('#auth-msg'),x.message,'error')}finally{busy=false;tunggu($('#auth-submit'),false)}};
$('#logout').onclick=async()=>{try{await api('/api/akun/keluar',{method:'POST'});location.reload()}catch(e){pesan($('#auth-msg'),e.message,'error')}};
$('#camera-detect').onclick=async()=>{const b=$('#camera-detect');tunggu(b,true);pesan($('#camera-msg'),'Memindai jaringan lokal untuk mencari IP Webcam...');try{const d=await api('/api/akun/kamera/deteksi',{method:'POST',body:'{}'});$('#camera-url').value=d.kamera_url;pesan($('#camera-msg'),d.pesan+' '+d.kamera_url,'ok')}catch(e){pesan($('#camera-msg'),e.message,'error')}finally{tunggu(b,false)}};
$('#camera-form').onsubmit=async e=>{e.preventDefault();const b=$('#camera-save');tunggu(b,true);try{const d=await api('/api/akun/konfigurasi/kamera',{method:'PUT',body:JSON.stringify({url:$('#camera-url').value,username:$('#camera-user').value,password:$('#camera-pass').value,hapus_password:$('#camera-clear-pass').checked})});$('#camera-url').value=d.kamera_url;$('#camera-pass').value='';$('#camera-clear-pass').checked=false;$('#camera-clear-wrap').hidden=true;pesan($('#camera-msg'),'Konfigurasi kamera tersimpan. Tekan Uji koneksi untuk memeriksa gambar.','ok');await muat()}catch(e){pesan($('#camera-msg'),e.message,'error')}finally{tunggu(b,false)}};
$('#camera-test').onclick=async()=>{const b=$('#camera-test');tunggu(b,true);try{const d=await api('/api/akun/kamera/uji',{method:'POST',body:'{}'});pesan($('#camera-msg'),d.pesan+' ('+d.byte+' byte).','ok')}catch(e){pesan($('#camera-msg'),e.message,'error')}finally{tunggu(b,false)}};
$('#camera-delete').onclick=async()=>{if(!(await tanya('Hapus konfigurasi kamera','Hapus alamat, username, dan password kamera akun ini?')))return;try{await api('/api/akun/konfigurasi/kamera',{method:'DELETE'});$('#camera-url').value=$('#camera-user').value=$('#camera-pass').value='';$('#camera-clear-pass').checked=false;$('#camera-clear-wrap').hidden=true;pesan($('#camera-msg'),'Konfigurasi kamera dihapus.','ok')}catch(e){pesan($('#camera-msg'),e.message,'error')}};
$('#telegram-form').onsubmit=async e=>{e.preventDefault();const b=$('#telegram-save');tunggu(b,true);try{await api('/api/akun/konfigurasi/telegram',{method:'PUT',body:JSON.stringify({token:$('#telegram-token').value,chat_id:$('#telegram-chat').value})});$('#telegram-token').value='';pesan($('#telegram-msg'),'Token dan Chat ID tersimpan terenkripsi.','ok')}catch(e){pesan($('#telegram-msg'),e.message,'error')}finally{tunggu(b,false)}};
$('#telegram-test').onclick=async()=>{const b=$('#telegram-test');tunggu(b,true);try{const d=await api('/api/akun/telegram/uji',{method:'POST',body:'{}'});pesan($('#telegram-msg'),d.pesan,'ok')}catch(e){pesan($('#telegram-msg'),e.message,'error')}finally{tunggu(b,false)}};
$('#telegram-delete').onclick=async()=>{if(!(await tanya('Hapus konfigurasi Telegram','Hapus token dan Chat ID Telegram akun ini?')))return;try{await api('/api/akun/konfigurasi/telegram',{method:'DELETE'});$('#telegram-token').value=$('#telegram-chat').value='';pesan($('#telegram-msg'),'Konfigurasi Telegram dihapus.','ok')}catch(e){pesan($('#telegram-msg'),e.message,'error')}};
setMode('login');muat();
