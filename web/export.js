/* Volne kurty */
var CUR_CITY='brno', CUR_SPORT='badminton', CUR_DAY='';
function updateView(){
  var pid='p-'+CUR_CITY+'-'+CUR_SPORT;
  var panel=document.getElementById(pid);
  document.querySelectorAll('.panel').forEach(function(e){e.hidden=e.id!==pid;});
  document.querySelectorAll('.cities a').forEach(function(a){a.classList.toggle('sel',a.dataset.c===CUR_CITY);});
  document.querySelectorAll('.sports a').forEach(function(a){a.classList.toggle('sel',a.dataset.s===CUR_SPORT);});
  document.querySelectorAll('.vbar[data-city]').forEach(function(v){
    v.hidden=!(v.dataset.city===CUR_CITY&&v.dataset.sport===CUR_SPORT);
  });
  var active=panel&&panel.dataset.hasVenues==='1';
  ['days-bar','view-bar','legend-bar'].forEach(function(id){
    var el=document.getElementById(id);
    if(el) el.hidden=!active;
  });
  if(active&&CUR_DAY){
    panel.querySelectorAll('.day').forEach(function(e){e.hidden=e.dataset.d!==CUR_DAY;});
    document.querySelectorAll('.days a').forEach(function(a){a.classList.toggle('sel',a.dataset.d===CUR_DAY);});
  }
  localStorage.setItem('sel_city',CUR_CITY);
  localStorage.setItem('sel_sport',CUR_SPORT);
  history.replaceState(null,'','#'+CUR_CITY+':'+CUR_SPORT+(active&&CUR_DAY?':'+CUR_DAY:''));
  applyVenues();
}
function showCity(c){CUR_CITY=c;updateView();}
function showSport(s){CUR_SPORT=s;updateView();}
function show(d){CUR_DAY=d;updateView();}
function toggleLater(a){document.body.classList.toggle('showlater');a.classList.toggle('on');}
function hidePast(){
  var now=new Date(),p=function(n){return String(n).padStart(2,'0');};
  var today=now.getFullYear()+'-'+p(now.getMonth()+1)+'-'+p(now.getDate());
  var hm=p(now.getHours())+':'+p(now.getMinutes());

  var firstValidDay='';
  document.querySelectorAll('.days a[data-d]').forEach(function(a){
    var pastDay=a.dataset.d<today;
    a.hidden=pastDay;
    if(!pastDay&&!firstValidDay) firstValidDay=a.dataset.d;
  });
  if(CUR_DAY&&CUR_DAY<today&&firstValidDay){
    CUR_DAY=firstValidDay;
    updateView();
  }

  document.querySelectorAll('.day[data-d="'+today+'"] tr[data-t]').forEach(function(r){
    if(r.hidden) return;
    if(r.dataset.t<hm){
      var nxt=r.nextElementSibling;
      if(nxt&&!nxt.hidden){
        var tbl=r.closest('table');
        var venues=Array.from(tbl.querySelectorAll('th[data-venue]')).map(function(th){return th.dataset.venue;});
        r.querySelectorAll('td[rowspan="2"]').forEach(function(td){
          td.removeAttribute('rowspan');
          var blk=td.querySelector('.blk.hr');
          if(blk) blk.classList.remove('hr');
          var idx=venues.indexOf(td.dataset.venue);
          var ref=Array.from(nxt.querySelectorAll('td[data-venue]')).find(function(c){
            return venues.indexOf(c.dataset.venue)>idx;
          });
          nxt.insertBefore(td,ref||null);
        });
      }
      r.hidden=true;
    }
  });
}
document.addEventListener('DOMContentLoaded',function(){
  var defC=document.querySelector('.cities a').dataset.c;
  var defS=document.querySelector('.sports a').dataset.s;
  var defD=document.querySelector('.days a').dataset.d;
  var c=localStorage.getItem('sel_city')||defC;
  var s=localStorage.getItem('sel_sport')||defS;
  var d=defD;
  var h=location.hash.slice(1);
  if(h){
    var parts=h.split(':');
    if(parts.length>=2&&document.getElementById('p-'+parts[0]+'-'+parts[1])){
      c=parts[0]; s=parts[1];
      if(parts[2]&&document.querySelector('.days a[data-d="'+parts[2]+'"]')) d=parts[2];
    }else if(document.querySelector('.days a[data-d="'+parts[0]+'"]')){
      d=parts[0];
    }
  }
  if(!document.getElementById('p-'+c+'-'+s)){c=defC;s=defS;}
  CUR_CITY=c; CUR_SPORT=s; CUR_DAY=d;
  updateView();
  hidePast();
  if('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js');
});
