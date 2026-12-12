let LIC=null;
function licenseView(err=''){document.body.className='login-shell';
 $('#app').innerHTML=`<div class="mq-login"><div class="mq-art" aria-hidden="true"></div><section class="mq-pane"><div class="mq-box"><div class="mq-brand"><div class="mq-logo">${MQMARK}<b class="mq-word">MERQAN</b></div><div class="mq-tag"><span class="t1">Less Complexity.</span> <span class="t2">More Control.</span></div></div><h1 class="mq-title">تفعيل النظام</h1><p class="muted" style="margin:0 0 14px">انتهت فترة التجربة المجانية. أرسل كود الجهاز التالي للمورد للحصول على مفتاح التفعيل.</p>
 <div class="mq-field" style="display:flex;align-items:center;gap:8px;background:var(--surface-2);border-radius:10px;padding:10px 14px;margin-bottom:12px"><code id="devcode" style="flex:1;letter-spacing:1px;font-weight:700">${esc(LIC.device_code)}</code><button type="button" class="sm secondary" id="devcopy">نسخ</button></div>
 ${err?`<p class="mq-err" role="alert">${esc(err)}</p>`:''}<div class="mq-form"><label class="mq-field"><input id="lk" type="text" placeholder="مفتاح التفعيل XXXX-XXXX-XXXX-XXXX" autocapitalize="characters" spellcheck="false" style="text-align:center;letter-spacing:1px;font-weight:700"></label><button type="button" class="mq-go" id="lgo"><span>تفعيل</span></button></div></div><p class="mq-copy"><span>MERQAN © ${new Date().getFullYear()}</span></p></section></div>`;
 $('#devcopy').onclick=()=>{navigator.clipboard?.writeText(LIC.device_code).catch(()=>{});$('#devcopy').textContent='تم النسخ';setTimeout(()=>{$('#devcopy').textContent='نسخ'},1500)};
 const go=async()=>{try{await api('/api/license/activate',{key:V('lk').trim()});location.reload()}catch(x){licenseView(x.message)}};
 $('#lgo').onclick=go;$('#lk').onkeydown=e=>{if(e.key=='Enter')go()};$('#lk').focus()}
async function licenseGate(){try{LIC=await api('/api/license/status')}catch(_){LIC={licensed:1}}
 if(!LIC.licensed&&!(LIC.trial_days_left>0)){licenseView();return true}
 return false}
