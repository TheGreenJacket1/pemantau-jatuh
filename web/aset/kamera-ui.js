(()=>{
  const $=s=>document.querySelector(s), form=$('#camera-form'), settings=$('#settings');
  if(!form||!settings)return;
  const H={'Content-Type':'application/json','X-Requested-With':'deteksi-jatuh'};
  let terakhirStatus=null, perangkatUSB=[], perangkatONVIF=[], profilONVIF=[], passwordTersimpan=false;

  async function api(url,opt={}){
    const r=await fetch(url,{credentials:'same-origin',...opt,headers:{...H,...(opt.headers||{})}});
    let d={};try{d=await r.json()}catch{}
    if(!r.ok){const e=Error(d.detail||'Permintaan gagal ('+r.status+').');e.status=r.status;e.data=d;throw e}
    return d;
  }
  const num=(id,min,max)=>{const x=Number($(id)?.value);return Number.isFinite(x)&&x>=min&&x<=max?x:null};
  const val=id=>($(id)?.value||'').trim();
  const show=(el,on)=>{if(el)el.hidden=!on};
  function notice(text,kind=''){const el=$('#camera-msg');el.textContent=text;el.className='notice'+(kind?' '+kind:'')}
  function renderType(){
    const type=$('#camera-type').value, dvrOnvif=type==='dvr_nvr'&&$('#camera-dvr-protocol').value==='onvif';
    document.querySelectorAll('[data-kamera-panel]').forEach(el=>show(el,el.dataset.kameraPanel===type||(el.dataset.kameraPanel==='onvif'&&(type==='onvif'||dvrOnvif))));
    show($('#camera-url-wrap'),type!=='usb');
    const label=$('#camera-url-label'), help=$('#camera-url-help'), input=$('#camera-url');
    if(type==='rtsp'){label.textContent='Alamat stream RTSP';input.placeholder='rtsp://192.168.1.20:554/stream1';help.textContent='Isi URL RTSP dari kamera. Pilih TCP atau UDP sesuai jaringan perangkat.'}
    else if(type==='http'){label.textContent='Alamat stream HTTP/HTTPS';input.placeholder='http://192.168.1.20:8080/video';help.textContent='Mendukung MJPEG, JPEG snapshot, dan endpoint video yang dapat dibaca FFmpeg. Deteksi otomatis hanya mencari IP Webcam.'}
    else if(type==='onvif'){label.textContent='URL RTSP langsung (opsional)';input.placeholder='Kosongkan untuk memakai profil ONVIF';help.textContent='Jika profil ONVIF sudah dipilih, URL boleh dikosongkan dan sistem mengambil URI stream dari perangkat.'}
    else {label.textContent='URL RTSP kustom (opsional)';input.placeholder='Kosongkan untuk memakai pola merek dan channel';help.textContent='Untuk DVR/NVR, isi host dan channel. URL kustom dipakai jika Anda sudah memiliki alamat stream.'}
    show($('#camera-detect'),type==='http');
    show($('#camera-usb-refresh'),type==='usb');
    const noAuth=type==='usb';show($('#camera-user')?.closest('.dua'),!noAuth);show($('#camera-clear-wrap'),!noAuth&&passwordTersimpan);
  }
  function payload(){
    const type=$('#camera-type').value, index=num('#camera-usb-device',0,32)??num('#camera-usb-index',0,32)??0;
    const port=num('#camera-port',1,65535), host=type==='onvif'?val('#camera-onvif-host'):val('#camera-host');
    let xaddr=val('#camera-onvif-xaddr');
    if(!xaddr&&host&&(type==='onvif'||(type==='dvr_nvr'&&$('#camera-dvr-protocol').value==='onvif'))){
      const p=port||(type==='onvif'?80:80), hostPath=host.includes('://')?host:'http://'+host;
      try{const u=new URL(hostPath);if(p!==80&&!u.port)u.port=String(p);if(!u.pathname||u.pathname==='/')u.pathname='/onvif/device_service';xaddr=u.toString()}catch{}
    }
    const selectedProfile=$('#camera-onvif-profile').selectedOptions[0];
    const usb=perangkatUSB.find(x=>String(x.index)===String(index));
    return {jenis:type,url:val('#camera-url'),host,port,path:val('#camera-path'),rtsp_transport:$('#camera-transport').value,
      usb_index:index,usb_nama:usb?.nama||'',onvif_xaddr:xaddr,onvif_profile_token:$('#camera-onvif-profile').value,
      onvif_profile_nama:selectedProfile?.dataset.nama||'',dvr_protokol:$('#camera-dvr-protocol').value,dvr_merek:$('#camera-dvr-brand').value,
      dvr_channel:num('#camera-dvr-channel',1,256)||1,dvr_substream:Number($('#camera-dvr-substream').value)||2,
      http_mode:$('#camera-http-mode').value,timeout_koneksi:num('#camera-timeout',2,30)||8,label_perangkat:val('#camera-label'),
      username:val('#camera-user'),password:$('#camera-pass').value,hapus_password:$('#camera-clear-pass').checked};
  }
  function showPreview(src){const img=$('#camera-preview'),empty=$('#camera-preview-empty');if(!src)return;img.onerror=()=>{img.hidden=true;empty.hidden=false};img.onload=()=>{img.hidden=false;empty.hidden=true};img.src=src}
  function previewFromEndpoint(){showPreview('/api/akun/kamera/pratinjau.jpg?t='+Date.now())}
  function setStatus(label,detail='',kind='wait'){
    const el=$('#camera-status');el.textContent=label||'Status belum tersedia';el.dataset.kind=kind;
    $('#camera-info').textContent=detail||'';
  }
  function cameraInfo(d){
    const x=d.kamera_detail||d.perangkat||{}, bits=[];
    if(x.perangkat_nama||x.nama||x.model)bits.push(x.perangkat_nama||x.nama||x.model);
    if(x.resolusi||d.resolusi)bits.push('Resolusi '+(x.resolusi||d.resolusi));
    if(x.codec||d.codec)bits.push('Codec '+(x.codec||d.codec));
    if(x.fps_sumber||d.fps)bits.push('sekitar '+(x.fps_sumber||d.fps)+' fps');
    if(x.transport||d.transport)bits.push('Transport '+(x.transport||d.transport).toUpperCase());
    return bits.join(' · ');
  }
  async function refreshStatus(){
    try{
      const d=await api('/api/akun/kamera/status',{headers:{}});terakhirStatus=d;
      const detail=d.kamera_detail||{}, label=detail.status_label||d.kamera_status_label||'Status kamera tersedia';
      const message=detail.pesan||d.pesan||'';
      const ok=Boolean(detail.terhubung||d.kamera_terhubung), running=Boolean(d.memantau||d.jalan);
      setStatus(label+(running?' · Pemantauan berjalan':''),[message,cameraInfo(d)].filter(Boolean).join(' '),ok?'ok':(d.kamera_status_kode==='menghubungkan'?'wait':'error'));
      $('#camera-connect').disabled=running;$('#camera-disconnect').disabled=!running;
      if(ok)previewFromEndpoint();
    }catch(e){if(e.status!==401)setStatus('Status kamera tidak dapat diperiksa.',e.message,'error')}
  }
  async function loadSaved(){
    try{
      const c=await api('/api/akun/konfigurasi',{headers:{}}), cfg=c.kamera_config||{};
      let type=cfg.jenis||c.kamera_jenis||'';
      if(!type)type=(c.kamera_url||'').match(/^rtsps?:/i)?'rtsp':((c.kamera_url||'').startsWith('usb://')?'usb':'http');
      $('#camera-type').value=['http','rtsp','onvif','usb','dvr_nvr'].includes(type)?type:'http';
      $('#camera-url').value=cfg.jenis==='usb'?'':(cfg.url||c.kamera_url||'');
      $('#camera-user').value=c.kamera_username||'';$('#camera-pass').value='';
      passwordTersimpan=Boolean(c.kamera_password_tersimpan);$('#camera-clear-pass').checked=false;show($('#camera-clear-wrap'),passwordTersimpan);
      $('#camera-transport').value=cfg.rtsp_transport||'tcp';$('#camera-http-mode').value=cfg.http_mode||'auto';
      $('#camera-host').value=cfg.host||'';$('#camera-port').value=cfg.port||'';$('#camera-path').value=cfg.path||'';
      $('#camera-onvif-xaddr').value=cfg.onvif_xaddr||'';$('#camera-onvif-host').value=cfg.host||'';
      $('#camera-dvr-brand').value=cfg.dvr_merek||'generik';$('#camera-dvr-protocol').value=cfg.dvr_protokol||'rtsp';
      $('#camera-dvr-channel').value=cfg.dvr_channel||1;$('#camera-dvr-substream').value=cfg.dvr_substream||2;
      $('#camera-timeout').value=cfg.timeout_koneksi||8;$('#camera-onvif-profile').dataset.savedToken=cfg.onvif_profile_token||'';
      $('#camera-usb-device').dataset.savedIndex=cfg.jenis==='usb'?String(cfg.usb_index??0):'';
      renderType();await refreshUSB();await refreshStatus();
    }catch(e){if(e.status!==401)notice('Pengaturan kamera belum dapat dimuat: '+e.message,'error')}
  }
  function saveButtonState(btn,on){if(btn)btn.disabled=on}
  async function saveConfig(){
    const b=$('#camera-save');saveButtonState(b,true);
    try{
      if($('#camera-type').value==='usb'&&!$('#camera-usb-device').value)throw Error('Pilih webcam USB yang terdeteksi sebelum menyimpan.');
      const d=await api('/api/akun/konfigurasi/kamera',{method:'PUT',body:JSON.stringify(payload())});
      passwordTersimpan=$('#camera-clear-pass').checked?false:(Boolean($('#camera-pass').value)||passwordTersimpan);
      $('#camera-pass').value='';$('#camera-clear-pass').checked=false;show($('#camera-clear-wrap'),passwordTersimpan&&$('#camera-type').value!=='usb');
      notice('Konfigurasi '+(d.kamera_jenis||'kamera')+' tersimpan. Uji koneksi sebelum memulai pemantauan.','ok');
      await refreshStatus();return true;
    }catch(e){notice(e.message,'error');return false}finally{saveButtonState(b,false)}
  }
  form.onsubmit=async e=>{e.preventDefault();await saveConfig()};
  $('#camera-type').addEventListener('change',()=>{renderType();if($('#camera-type').value==='usb')refreshUSB()});
  $('#camera-dvr-protocol').addEventListener('change',renderType);
  $('#camera-usb-refresh').onclick=refreshUSB;
  async function refreshUSB(){
    const select=$('#camera-usb-device'), note=$('#camera-usb-note');if(!select)return;
    try{
      const selected=select.value||select.dataset.savedIndex||'';
      const d=await api('/api/akun/kamera/usb',{headers:{}});perangkatUSB=d.perangkat||[];select.replaceChildren();
      if(!d.usb_diizinkan){select.add(new Option('Webcam USB dinonaktifkan oleh server',''));select.disabled=true;note.textContent='Minta administrator server mengaktifkan izin webcam lokal jika diperlukan.';return}
      select.disabled=false;
      if(!perangkatUSB.length)select.add(new Option('Tidak ada perangkat USB terdeteksi',''));
      for(const x of perangkatUSB){const label=[x.nama||('Webcam #'+x.index),x.resolusi,x.sedang_dipakai?'sedang dipakai':''].filter(Boolean).join(' · ');const o=new Option(label,String(x.index));o.disabled=!x.tersedia&&!x.sedang_dipakai;select.add(o)}
      if(selected&&!perangkatUSB.some(x=>String(x.index)===selected))select.add(new Option('Webcam #'+selected+' (belum terdeteksi)',selected));
      select.value=selected;
      note.textContent=perangkatUSB.length?'Pilih webcam yang tersedia. Perangkat yang sedang dipakai tetap ditampilkan.':'Tidak ada webcam terdeteksi pada server saat ini.';
    }catch(e){select.replaceChildren(new Option('Daftar perangkat tidak tersedia',''));note.textContent=e.message}
  }
  $('#camera-onvif-scan').onclick=async()=>{
    const b=$('#camera-onvif-scan');saveButtonState(b,true);$('#camera-onvif-info').textContent='Mencari perangkat ONVIF pada jaringan lokal…';
    try{
      const d=await api('/api/akun/kamera/onvif/temukan',{method:'POST',body:'{}'});perangkatONVIF=d.perangkat||[];
      const sel=$('#camera-onvif-device');sel.replaceChildren(new Option(perangkatONVIF.length?'Pilih perangkat':'Tidak ada perangkat ONVIF ditemukan',''));
      perangkatONVIF.forEach((x,i)=>sel.add(new Option([x.nama,x.host,x.lokasi].filter(Boolean).join(' · '),String(i))));
      $('#camera-onvif-info').textContent=perangkatONVIF.length?'Pilih perangkat, lalu ambil profil video.':'Tidak ditemukan perangkat; isi alamat layanan ONVIF secara manual.';
    }catch(e){$('#camera-onvif-info').textContent=e.message}
    finally{saveButtonState(b,false)}
  };
  $('#camera-onvif-device').addEventListener('change',()=>{
    const x=perangkatONVIF[Number($('#camera-onvif-device').value)];if(!x)return;
    $('#camera-onvif-xaddr').value=x.xaddr||'';$('#camera-onvif-host').value=x.host||'';
    profilONVIF=[];$('#camera-onvif-profile').replaceChildren(new Option('Ambil profil video terlebih dahulu',''));
  });
  $('#camera-onvif-profiles').onclick=async()=>{
    const b=$('#camera-onvif-profiles');saveButtonState(b,true);$('#camera-onvif-info').textContent='Mengambil informasi perangkat dan profil video…';
    try{
      const d=await api('/api/akun/kamera/onvif/profil',{method:'POST',body:JSON.stringify({xaddr:val('#camera-onvif-xaddr'),host:val('#camera-onvif-host')||( $('#camera-type').value==='dvr_nvr'?val('#camera-host'):''),port:num('#camera-port',1,65535),path:val('#camera-path'),username:val('#camera-user'),password:$('#camera-pass').value})});
      if(d.xaddr)$('#camera-onvif-xaddr').value=d.xaddr;
      const info=d.perangkat||{};$('#camera-onvif-info').textContent=[info.manufacturer,info.model,info.firmware_version,info.serial_number].filter(Boolean).join(' · ')||'Informasi perangkat diterima.';
      profilONVIF=d.profil||[];const sel=$('#camera-onvif-profile');sel.replaceChildren(new Option(profilONVIF.length?'Pilih profil video':'Profil video tidak tersedia',''));
      profilONVIF.forEach((x,i)=>{const res=x.lebar&&x.tinggi?x.lebar+'×'+x.tinggi:'';const o=new Option([x.nama||x.token,res].filter(Boolean).join(' · '),x.token||String(i));o.dataset.nama=x.nama||'';sel.add(o)});
      sel.value=sel.dataset.savedToken||'';
    }catch(e){$('#camera-onvif-info').textContent=e.message}
    finally{saveButtonState(b,false)}
  };
  $('#camera-detect').onclick=async()=>{
    const b=$('#camera-detect');saveButtonState(b,true);notice('Mencari IP Webcam pada jaringan lokal…');
    try{const d=await api('/api/akun/kamera/deteksi',{method:'POST',body:'{}'});$('#camera-type').value='http';$('#camera-url').value=d.kamera_url||'';renderType();notice(d.pesan||'Alamat kamera ditemukan.','ok')}
    catch(e){notice(e.message,'error')}finally{saveButtonState(b,false)}
  };
  $('#camera-test').onclick=async()=>{
    const b=$('#camera-test');saveButtonState(b,true);notice('Menguji koneksi kamera…');
    try{
      if($('#camera-type').value==='usb'&&!$('#camera-usb-device').value)throw Error('Pilih webcam USB yang terdeteksi sebelum menguji koneksi.');
      const d=await api('/api/akun/kamera/uji',{method:'POST',body:JSON.stringify(payload())});
      const info=cameraInfo(d);setStatus(d.status_label||'Koneksi berhasil', [d.pesan,info].filter(Boolean).join(' '),'ok');
      if(d.pratinjau_data_url)showPreview(d.pratinjau_data_url);else previewFromEndpoint();notice(d.pesan||'Koneksi berhasil diuji.','ok');
    }catch(e){setStatus(e.data?.status_label||'Koneksi gagal',e.data?.detail||e.message,'error');notice(e.data?.detail||e.message,'error')}
    finally{saveButtonState(b,false);await refreshStatus()}
  };
  $('#camera-connect').onclick=async()=>{
    const b=$('#camera-connect');saveButtonState(b,true);notice('Menyimpan konfigurasi sebelum menghubungkan…');
    try{
      const ok=await saveConfig();if(!ok)return;
      notice('Memulai pemantauan dan memeriksa kamera…');await api('/api/monitor/mulai',{method:'POST',body:'{}'});await refreshStatus();
    }catch(e){notice(e.message,'error');setStatus('Pemantauan belum dimulai',e.message,'error')}
    finally{saveButtonState(b,false)}
  };
  $('#camera-disconnect').onclick=async()=>{
    const b=$('#camera-disconnect');saveButtonState(b,true);
    try{await api('/api/monitor/berhenti',{method:'POST',body:'{}'});notice('Pemantauan untuk akun ini dihentikan.','ok');await refreshStatus()}
    catch(e){notice(e.message,'error')}finally{saveButtonState(b,false)}
  };
  async function confirmDelete(){
    const dlg=$('#konfirmasi');if(!dlg?.showModal)return window.confirm('Hapus alamat dan kredensial kamera tersimpan?');
    $('#konf-judul').textContent='Hapus konfigurasi kamera';$('#konf-isi').textContent='Alamat, username, dan password kamera akun ini akan dihapus. Pemantauan yang sedang berjalan akan dihentikan.';$('#konf-ya').textContent='Hapus kamera';
    dlg.returnValue='';dlg.showModal();return new Promise(resolve=>dlg.addEventListener('close',()=>resolve(dlg.returnValue==='ya'),{once:true}));
  }
  $('#camera-delete').onclick=async()=>{
    if(!await confirmDelete())return;
    try{await api('/api/akun/konfigurasi/kamera',{method:'DELETE'});form.reset();passwordTersimpan=false;$('#camera-type').value='http';$('#camera-user').value=$('#camera-pass').value='';
      $('#camera-clear-pass').checked=false;show($('#camera-clear-wrap'),false);$('#camera-preview').hidden=true;$('#camera-preview-empty').hidden=false;renderType();notice('Konfigurasi kamera dihapus dan koneksi dihentikan.','ok');await refreshStatus()}
    catch(e){notice(e.message,'error')}
  };
  const observer=new MutationObserver(()=>{if(!settings.hidden)setTimeout(()=>{if(!settings.hidden)loadSaved()},180)});
  observer.observe(settings,{attributes:true,attributeFilter:['hidden']});
  if(!settings.hidden)setTimeout(loadSaved,180);
  $('#camera-preview').onerror=()=>{if(!$('#camera-preview').src.startsWith('data:')){$('#camera-preview').hidden=true;$('#camera-preview-empty').hidden=false}};
  setInterval(()=>{if(!settings.hidden)refreshStatus()},4000);
  renderType();
})();
