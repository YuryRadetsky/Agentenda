/* One interface, English/Russian; only UI-owned text is translated. */
(function(){
 'use strict';
 const key='agentdesk-language';let language='en';try{const saved=localStorage.getItem(key);if(saved==='en'||saved==='ru')language=saved;else if(navigator.language?.toLowerCase().startsWith('ru'))language='ru';}catch{}
 const english=window.AgentDeskEnglish||{},ready=window.AgentDeskEnglishReady===true;
 if(!ready)language="ru";
 function t(text){return language==='en'&&typeof text==='string'&&Object.prototype.hasOwnProperty.call(english,text)?english[text]:text;}
 const locale=language==='ru'?'ru-RU':'en-GB';document.documentElement.lang=language;
 function localizeStatic(){if(language!=='en')return;const walker=document.createTreeWalker(document.documentElement,NodeFilter.SHOW_TEXT);let node;while(node=walker.nextNode()){const parent=node.parentElement;if(!parent||parent.closest('script,style,[data-i18n-skip]'))continue;const original=node.nodeValue,trimmed=original.trim();if(trimmed&&typeof english[trimmed]==='string')node.nodeValue=original.replace(trimmed,english[trimmed]);}
 for(const el of document.querySelectorAll('[title],[aria-label],[placeholder]')){if(el.closest('[data-i18n-skip]'))continue;for(const attr of ['title','aria-label','placeholder'])if(el.hasAttribute(attr))el.setAttribute(attr,t(el.getAttribute(attr)));}}
 function bind(){for(const select of document.querySelectorAll('[data-desk-language]')){if(!ready){select.closest(".locale-selector").hidden=true;continue;}select.value=language;select.addEventListener('change',()=>{const value=select.value;if(value!=='en'&&value!=='ru')return;try{localStorage.setItem(key,value);}catch{}location.reload();});}}
 window.DeskI18n=Object.freeze({t,locale,language});localizeStatic();bind();
})();
