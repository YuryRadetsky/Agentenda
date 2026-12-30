/* The session token arrives only in the launch link's fragment, never in served pages. */
'use strict';
window.AgentdeskToken=(()=>{
  const key='agentdesk-session',launch=()=>/^#key=([A-Za-z0-9_-]+)$/.exec(location.hash)?.[1];
  // Opening a new launch link in an existing tab changes only the fragment.
  window.addEventListener('hashchange',()=>{if(launch())location.reload();});
  const token=launch();
  if(token){
    history.replaceState(null,'',location.pathname+location.search);
    try{localStorage.setItem(key,token);}catch{}
    return token;
  }
  try{return localStorage.getItem(key)||'';}catch{return '';}
})();
