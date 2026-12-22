"""Embedded layout and controls for portable game pages."""

SCRIPT = """
for(const button of document.querySelectorAll('button')){
 button.onclick=()=>{
   for(const sibling of button.parentElement.children)
     sibling.setAttribute('aria-pressed',sibling===button);
   if(button.dataset.page){
     for(const panel of document.querySelectorAll('main>section'))
       panel.hidden=panel.id!==button.dataset.page;
     if(button.parentElement.getBoundingClientRect().top<=1)button.parentElement.scrollIntoView();
   }else{
     for(const play of button.closest('.feed').querySelectorAll('.play'))
       play.hidden=!play.classList.contains(button.dataset.filter);
   }
 };
}
"""
STYLE = """
*{box-sizing:border-box}
body{margin:auto;background:#070c13;color:white;font:15px/1.35 -apple-system,BlinkMacSystemFont,"Helvetica Neue",Arial,sans-serif;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
body:before{content:"";position:fixed;inset:0;z-index:-1;background:
linear-gradient(180deg,transparent,#04081066 55%,#050911f5),
radial-gradient(ellipse 1.3px 1.7px at 1px 1.5px,#01091630,transparent) 0 0/4px 5px,
radial-gradient(ellipse 1.3px 1.7px at 3px 4px,#01091630,transparent) 0 0/4px 5px,
repeating-linear-gradient(62deg,#ffffff09 0px,transparent 1px,transparent 3px),

linear-gradient(99deg,var(--left) 30%,var(--right) 70%)}
main,nav{max-width:800px;margin:auto;padding:0 12px;text-align:center}
nav,.row,.leader,.compare,.metrics,.tabs,.filters,nav div,.brand{display:flex;align-items:center;justify-content:space-between;gap:10px}
nav{padding:19px 20px;font-size:13px;font-weight:700}
.brand{font-size:19px;letter-spacing:-.9px;gap:5px}
.brand svg{width:23px;transform:rotate(32deg)}
a{color:inherit;text-decoration:none}a:hover{text-decoration:underline}
i{display:inline-block;width:10px;height:10px;border-radius:50%;box-shadow:0 0 0 1px #fff5;margin-right:6px}
.score{display:grid;grid-template-columns:1fr 50px 1fr;margin:14px auto 18px;max-width:590px;font-size:21px;font-weight:700;text-shadow:0 2px 10px #0002}
.score strong{display:block;font-size:clamp(76px,21vw,112px);letter-spacing:-1px;line-height:1;transform:scaleX(.75);font-weight:950}
.dim{opacity:.79}.score b{font-size:16px;margin-top:clamp(28px,8vw,46px)}
.score svg{display:block;margin:12px auto 5px;width:46px;filter:drop-shadow(0 3px 4px #0003)}
small{font-size:12px;font-weight:600;color:#ffffffe6}.score small{display:block;font-size:13px;margin-top:3px}
.watch,.card,.play,.hero{border:1px solid #ffffff30;border-radius:21px;background:linear-gradient(115deg,#ffffff12,#ffffff06),#0713216b}
.watch{display:inline-block;padding:11px 21px;font-weight:bold;font-size:14px;margin-bottom:10px;background:#131b274d}
.tabs{position:sticky;top:0;z-index:3;padding:11px 0;margin:0 auto 4px;backdrop-filter:blur(24px);-webkit-backdrop-filter:blur(24px);border-radius:20px;gap:1px}
button{border:0;color:#ffffffe6;background:transparent;font-family:inherit;font-size:clamp(13px,3.9vw,16px);font-weight:650;cursor:pointer;border-radius:30px;padding:10px 4px;flex:auto}
button[aria-pressed=true]{color:#0a1019;background:white}
h1,h2,h3{margin:0;line-height:1.22;letter-spacing:-.45px}h1{font-size:38px}h2{margin:22px 0 12px;font-size:19px}h3{font-size:18px;margin-bottom:12px}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}
.pad,.hero{padding:16px}.hero{margin-top:14px}.hero .kicker{display:block;margin-bottom:10px}
.leader{border-top:1px solid #ffffff24;padding:11px 0;text-align:left}.leader a{font-weight:650}
.grid .leader{display:grid;grid-template-columns:1fr auto;gap:2px}.grid .leader span:first-child{grid-column:1/3;color:#fffc;font-size:13px}
.compare{margin-top:11px}.compare span{color:#fffd;font-size:15px}
.compare b,.leader b{font-size:21px;letter-spacing:-.7px;transform:scaleX(.84)}
.bar{display:flex;gap:4px;height:6px;margin:4px 0 6px}
.bar span{border-radius:6px;background:var(--AWAY);box-shadow:inset 0 0 0 1px #fff3}.bar span+span{background:var(--HOME)}
.scroll{overflow-x:auto}table{border-spacing:0;width:100%;white-space:nowrap;font-size:14px}
th,td{text-align:right;padding:12px 9px;border-bottom:1px solid #fff2}
th:first-child{text-align:left;position:sticky;left:0;background:#19282f;white-space:normal;min-width:75px;max-width:140px}
thead,.total,tbody tr:hover{background:#ffffff16}thead{font-size:12px;color:#fffc}
td:first-of-type,.total{font-weight:bold}.unknown{color:#ffdf99;font-size:12px}tbody a:after{content:" ›";opacity:.55}
.filters{background:#06132655;border-radius:28px;padding:3px;gap:0}.filters button{font-size:13px}
.play{text-align:left;margin:9px 0;padding:15px 20px;position:relative}
.play:before{content:"";position:absolute;top:14px;bottom:14px;left:8px;width:3px;background:var(--AWAY);border-radius:5px}
.play.HOME:before{left:auto;right:8px;background:var(--HOME)}
.play p{margin:6px 0 0;color:#fffd}.time{font-weight:700;white-space:nowrap;padding:6px 0 6px 8px}
footer{padding:30px 0;color:#fffb;font-size:12px}
.metrics{flex-wrap:wrap;margin:16px 0 0}.metrics b{font-size:24px;display:block}
section:target .hero{border-color:#fffb}
@media(min-width:650px){.pad{padding:23px 30px}.tabs{max-width:490px}.grid .leader{display:flex}.compare{margin-top:14px}}
"""
