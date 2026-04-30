
(function(){
  const flashes=document.querySelectorAll('.flash');
  flashes.forEach((el,i)=>setTimeout(()=>{el.style.opacity='0';el.style.transform='translateY(-8px)';setTimeout(()=>el.remove(),300)},4200+i*350));
  document.querySelectorAll('[data-confirm]').forEach(btn=>{
    btn.addEventListener('click',e=>{
      if(!confirm(btn.dataset.confirm||'Are you sure?')) e.preventDefault();
    });
  });
  const essay=document.querySelector('[data-essay-editor]');
  const counter=document.querySelector('[data-word-counter]');
  if(essay&&counter){
    const update=()=>{
      const words=(essay.value.trim().match(/\b[\w'-]+\b/g)||[]).length;
      counter.textContent=words+' words';
      localStorage.setItem('englishlife_draft_'+(essay.dataset.topicId||'topic'), essay.value);
    };
    const key='englishlife_draft_'+(essay.dataset.topicId||'topic');
    if(!essay.value && localStorage.getItem(key)) essay.value=localStorage.getItem(key);
    essay.addEventListener('input',update); update();
  }
})();
