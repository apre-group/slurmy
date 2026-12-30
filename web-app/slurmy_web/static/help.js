'use strict';
// Explanatory texts sit behind an (i) (see templates/_help.html). They open when the pointer rests on the (i) for
// a second, and at once when the (i) gets the keyboard focus or a click; Escape closes them. The text is a popover, so
// that no panel, dialog or scrolling box cuts it off, placed next to its (i) and kept inside the window.
(()=>{
 const canPopover=typeof HTMLElement.prototype.showPopover==='function';
 const HOVER_DELAY=1000;
 let waiting=null,opening=0;
 const stopWaiting=()=>{clearTimeout(opening);waiting=null;};
 let open=null,kept=false,closing=0,count=0; // kept: opened by the keyboard or a click, so it stays when the pointer leaves.
 const textOf=info=>[...info.children].find(node=>node.classList.contains('path-info-text'));
 function place(info,text){
  const icon=info.querySelector('.path-info-icon').getBoundingClientRect(),gap=6,edge=8;
  const width=text.offsetWidth,height=text.offsetHeight,below=icon.bottom+gap,above=icon.top-gap-height;
  text.style.left=Math.max(edge,Math.min(icon.left,innerWidth-width-edge))+'px';
  text.style.top=(below+height<=innerHeight-edge?below:above>=edge?above:Math.max(edge,innerHeight-height-edge))+'px';
 }
 function hide(){
  clearTimeout(closing);
  if(!open)return;
  const text=textOf(open);open=null;
  if(text?.isConnected&&text.matches(':popover-open'))text.hidePopover();
 }
 function show(info,keep=false){
  clearTimeout(closing);stopWaiting();
  const text=textOf(info);if(!text)return;
  if(open===info){kept||=keep;return;}
  hide();
  const icon=info.querySelector('.path-info-icon');
  if(!text.id)text.id=`help-text-${++count}`;
  if(!icon.hasAttribute('aria-describedby'))icon.setAttribute('aria-describedby',text.id);
  text.popover='manual';text.showPopover();open=info;kept=keep;place(info,text);
 }
 // Text inside a heading or a label must not fold the section or move the focus when it is clicked or selected.
 document.addEventListener('click',event=>{
  if(!event.target.closest?.('.path-info-text')||event.target.closest('a'))return;
  event.preventDefault();event.stopPropagation();
 },true);
 if(!canPopover){document.documentElement.classList.add('no-popover');return;}
 const infoAt=target=>target?.closest?.('.path-info');
 document.addEventListener('pointerover',event=>{
  const info=infoAt(event.target);
  if(info&&info===open){clearTimeout(closing);stopWaiting();return;}
  if(info!==waiting){
   stopWaiting();
   if(info){waiting=info;opening=setTimeout(()=>show(info),HOVER_DELAY);}
  }
  if(open&&!kept){clearTimeout(closing);closing=setTimeout(hide,150);}
 });
 document.documentElement.addEventListener('pointerleave',()=>{stopWaiting();if(!kept)hide();});
 document.addEventListener('focusin',event=>{const info=infoAt(event.target);if(info&&event.target.matches(':focus-visible'))show(info,true);else if(!info)hide();});
 document.addEventListener('focusout',event=>{if(open?.contains(event.target)&&!open.matches(':hover'))hide();});
 document.addEventListener('click',event=>{
  stopWaiting();
  const icon=event.target.closest?.('.path-info-icon');
  if(!icon){if(open&&!infoAt(event.target))hide();}
  else if(icon.id)hide(); // This (i) opens a dialog with more.
  else show(infoAt(icon),true);
 });
 document.addEventListener('keydown',event=>{stopWaiting();if(event.key==='Escape'&&open){hide();event.preventDefault();}},true);
 // The text follows its (i) when something scrolls, and closes when the (i) leaves the window or disappears.
 function follow(event){
  if(!open||textOf(open)?.contains(event.target))return;
  const icon=open.querySelector('.path-info-icon').getBoundingClientRect();
  if(!icon.width||icon.bottom<0||icon.top>innerHeight)hide();else place(open,textOf(open));
 }
 document.addEventListener('scroll',follow,true);addEventListener('resize',follow);
})();
