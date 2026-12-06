document.body.classList.add('js');
if('IntersectionObserver' in window){var io=new IntersectionObserver(function(es){es.forEach(function(e){if(e.isIntersecting){e.target.classList.add('in');io.unobserve(e.target);}});},{threshold:.12});document.querySelectorAll('.reveal').forEach(function(el){io.observe(el);});}
setTimeout(function(){document.querySelectorAll('.reveal').forEach(function(el){el.classList.add('in');});},1600);
document.querySelectorAll('input[name=ts]').forEach(function(i){i.value=Math.floor(Date.now()/1000);});
document.querySelectorAll('form[data-confirm]').forEach(function(f){f.addEventListener('submit',function(e){if(!confirm(f.dataset.confirm))e.preventDefault();});});
document.querySelectorAll('.menu a').forEach(function(a){a.addEventListener('click',function(){document.body.classList.remove('menu-open');});});
document.querySelector('[data-menu-toggle]')?.addEventListener('click', () => {
    document.body.classList.toggle('menu-open');
});
document.querySelector('[data-submit-on-change]')?.addEventListener('change', event => {
    event.target.form.requestSubmit();
});
