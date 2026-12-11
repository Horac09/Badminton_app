/* Volne kurty */
function getHiddenVenues(){
  try{return JSON.parse(localStorage.getItem('hidden_venues')||'[]');}catch(e){return [];}
}
function activeVenueButtons(){
  return Array.from(document.querySelectorAll('.vbar:not([hidden]) .vbtn[data-venue]'));
}
function applyVenues(){
  var hidden=getHiddenVenues();
  var st=document.getElementById('venue-filter-style');
  if(st){
    st.textContent=hidden.map(function(v){
      var esc=(window.CSS&&CSS.escape)?CSS.escape(v):v.replace(/"/g,'\\"');
      return 'table.grid [data-venue="'+esc+'"],.list [data-venue="'+esc+'"]{display:none!important}';
    }).join('');
  }
  var btns=activeVenueButtons();
  btns.forEach(function(b){b.classList.toggle('on',hidden.indexOf(b.dataset.venue)===-1);});
  var visibleHidden=btns.filter(function(b){return hidden.indexOf(b.dataset.venue)!==-1;}).length;
  var rst=document.getElementById('vreset');
  if(rst) rst.hidden=visibleHidden===0;
  var msg=document.getElementById('all-hidden-msg');
  if(msg) msg.hidden=!(btns.length>0&&visibleHidden>=btns.length);
  setHH();
}
function toggleVenue(v){
  var hidden=getHiddenVenues();
  var i=hidden.indexOf(v);
  if(i===-1) hidden.push(v); else hidden.splice(i,1);
  localStorage.setItem('hidden_venues',JSON.stringify(hidden));
  applyVenues();
}
function resetVenues(){
  var activeNames=activeVenueButtons().map(function(b){return b.dataset.venue;});
  var hidden=getHiddenVenues().filter(function(v){return activeNames.indexOf(v)===-1;});
  localStorage.setItem('hidden_venues',JSON.stringify(hidden));
  applyVenues();
}
function setLang(lang){
  localStorage.setItem('lang',lang);
  document.documentElement.lang=lang;
  document.title=(lang==='en')?'Free Courts · CZ':'Volné kurty · ČR';
  document.querySelectorAll('[data-en]').forEach(function(el){
    if(el.dataset.cs===undefined) el.dataset.cs=el.textContent;
    el.textContent=(lang==='en')?el.dataset.en:el.dataset.cs;
  });
  document.querySelectorAll('[data-title-en]').forEach(function(el){
    if(el.dataset.titleCs===undefined) el.dataset.titleCs=el.title;
    el.title=(lang==='en')?el.dataset.titleEn:el.dataset.titleCs;
  });
  document.querySelectorAll('.langsw button').forEach(function(b){
    b.classList.toggle('on',b.dataset.l===lang);
  });
  setHH();
}
(function(){
  var t=localStorage.getItem('theme')||'system';
  if(t!=='system')document.documentElement.dataset.theme=t;
  applyVenues();
})();
function setTheme(t){
  localStorage.setItem('theme',t);
  if(t==='system')delete document.documentElement.dataset.theme;else document.documentElement.dataset.theme=t;
  document.querySelectorAll('.themesw button').forEach(function(b){b.classList.toggle('on',b.dataset.t===t);});
}
function setHH(){
  var h=document.querySelector('header');
  if(h)document.documentElement.style.setProperty('--hh',h.offsetHeight+'px');
}
document.addEventListener('DOMContentLoaded',function(){
  setTheme(localStorage.getItem('theme')||'system');
  setLang(localStorage.getItem('lang')||'cs');
  applyVenues();
  setHH();
});
addEventListener('resize',setHH);
addEventListener('load',setHH);
document.addEventListener('click',function(e){
  document.querySelectorAll('details[open]').forEach(function(d){
    if(!d.contains(e.target)) d.open=false;
  });
});
document.addEventListener('toggle',function(e){
  if(e.target.open) document.querySelectorAll('details[open]').forEach(function(d){if(d!==e.target)d.open=false;});
},true);
