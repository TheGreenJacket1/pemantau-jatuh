const tInput=document.getElementById('t'),toggleBtn=document.getElementById('toggle-t');
toggleBtn.addEventListener('click',()=>{
  const tampil=tInput.type==='password';
  tInput.type=tampil?'text':'password';
  toggleBtn.setAttribute('aria-pressed',String(tampil));
  toggleBtn.setAttribute('aria-label',tampil?'Sembunyikan kata sandi':'Tampilkan kata sandi');
  toggleBtn.textContent=tampil?'Tutup':'Lihat';
});
document.getElementById('f').addEventListener('submit',async ev=>{
  ev.preventDefault();const b=document.getElementById('b'),e=document.getElementById('e');
  b.disabled=true;e.textContent='';tInput.removeAttribute('aria-invalid');
  try{const r=await fetch('/api/masuk',{method:'POST',headers:{'Content-Type':'application/json','X-Requested-With':'deteksi-jatuh'},
    body:JSON.stringify({token:tInput.value})});
    if(r.ok){location.reload();return}
    const d=await r.json().catch(()=>({}));e.textContent=d.detail||'Gagal masuk.';
    tInput.setAttribute('aria-invalid','true');tInput.focus();
  }catch(x){e.textContent='Server tidak terjangkau.'}
  b.disabled=false;
});
