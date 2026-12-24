'use strict';
// Resolve legacy system preferences once, then keep a fixed colour mode.
function applyColorMode(value){
  if(value==='system'){
    value=initialMode==='light'||initialMode==='dark'?initialMode:
      (matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light');
  }
  if(!['light','dark','eye'].includes(value))value='light';
  const data=document.documentElement.dataset;
  data.mode=value;
  data.theme=value;
  return value;
}
let initialMode;
try{initialMode=localStorage.getItem('paperMT.theme')}catch{}
applyColorMode(initialMode);
