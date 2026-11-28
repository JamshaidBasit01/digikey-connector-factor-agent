"""PinFactor brand: logo mark, splash screen and header (inline SVG + CSS, no external assets)."""
from __future__ import annotations

NAME = "PinFactor"
TAGLINE = "Connector Price Intelligence"
FULL_NAME = "Connector Manufacturer Price Factor Agent"


def logo_svg(size: int = 40, uid: str = "a", animated: bool = False) -> str:
    """Logo mark: a plug with pins mating into a receptacle, on a blue-cyan tile."""
    cls = ' class="pf-anim"' if animated else ""
    return f"""<svg{cls} width="{size}" height="{size}" viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg"
 role="img" aria-label="{NAME} logo">
<defs>
 <linearGradient id="pfg-{uid}" x1="0" y1="0" x2="1" y2="1">
  <stop offset="0" stop-color="#2563EB"/><stop offset="1" stop-color="#06B6D4"/>
 </linearGradient>
 <linearGradient id="pfs-{uid}" x1="0" y1="0" x2="0" y2="1">
  <stop offset="0" stop-color="#FFFFFF" stop-opacity=".22"/><stop offset="1" stop-color="#FFFFFF" stop-opacity="0"/>
 </linearGradient>
</defs>
<rect class="pf-tile" x="2" y="2" width="60" height="60" rx="15" fill="url(#pfg-{uid})"/>
<rect x="2" y="2" width="60" height="30" rx="15" fill="url(#pfs-{uid})"/>
<g class="pf-plug">
 <rect x="9" y="19" width="19" height="26" rx="5" fill="#F8FAFC"/>
 <rect x="13" y="24" width="3" height="16" rx="1.5" fill="#2563EB" opacity=".35"/>
 <rect class="pf-pin" x="27" y="23.5" width="11" height="3.2" rx="1.6" fill="#E0F2FE"/>
 <rect class="pf-pin" x="27" y="30.4" width="11" height="3.2" rx="1.6" fill="#E0F2FE"/>
 <rect class="pf-pin" x="27" y="37.3" width="11" height="3.2" rx="1.6" fill="#E0F2FE"/>
</g>
<path class="pf-socket" d="M41 17.5 H50 a5 5 0 0 1 5 5 V41.5 a5 5 0 0 1 -5 5 H41" fill="none" stroke="#F8FAFC"
 stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
<circle class="pf-spark" cx="39.5" cy="32" r="2.4" fill="#FDE68A"/>
</svg>"""


CSS = """
/* ---------------- brand ---------------- */
.pf-brand { display: flex; align-items: center; gap: 14px; }
.pf-brand .pf-name { font-weight: 800; letter-spacing: -.02em; color: #F8FAFC; line-height: 1.05; }
.pf-brand .pf-name span { background: linear-gradient(90deg, #60A5FA, #22D3EE); -webkit-background-clip: text;
                          background-clip: text; color: transparent; }
.pf-brand .pf-tag { color: #94A3B8; font-size: .78rem; letter-spacing: .14em; text-transform: uppercase; margin-top: 3px; }
.pf-side { padding: 2px 0 14px 0; margin-bottom: 10px; border-bottom: 1px solid #1E293B; }
.pf-side .pf-name { font-size: 1.25rem; }
.pf-side .pf-tag { font-size: .62rem; }
.hero .pf-name { font-size: clamp(1.5rem, 3.4vw, 2.1rem); }
.hero .pf-title { color: #CBD5E1; font-weight: 600; font-size: clamp(.95rem, 1.8vw, 1.08rem); margin: 14px 0 4px 0; }
.pf-badge { margin-left: auto; align-self: flex-start; font-size: .7rem; letter-spacing: .08em; text-transform: uppercase;
            color: #86EFAC; border: 1px solid rgba(34,197,94,.4); background: rgba(34,197,94,.1); padding: 4px 10px;
            border-radius: 999px; white-space: nowrap; }
.pf-badge::before { content: ""; display: inline-block; width: 7px; height: 7px; border-radius: 50%; background: #22C55E;
                    margin-right: 6px; box-shadow: 0 0 8px #22C55E; vertical-align: 1px; }
@media (max-width: 640px) { .pf-badge { display: none; } }

/* ---------------- splash ---------------- */
#pf-splash { position: fixed; inset: 0; z-index: 1000000; display: flex; flex-direction: column; align-items: center;
             justify-content: center; gap: 18px; pointer-events: none;
             background: radial-gradient(900px 500px at 50% 35%, #142650 0%, #0A0F1C 60%, #070B14 100%);
             animation: pf-out .6s ease 2.7s forwards; }
#pf-splash .pf-logo-wrap { position: relative; display: grid; place-items: center; }
#pf-splash .pf-logo-wrap::before { content: ""; position: absolute; width: 150px; height: 150px; border-radius: 40px;
             border: 2px solid rgba(34,211,238,.5); animation: pf-ring 1.6s ease-out .9s 2 both; }
#pf-splash .pf-anim .pf-tile { transform-origin: 32px 32px; animation: pf-pop .7s cubic-bezier(.2,.9,.3,1.3) both; }
#pf-splash .pf-anim .pf-plug { animation: pf-plug .8s cubic-bezier(.3,.8,.3,1) .35s both; }
#pf-splash .pf-anim .pf-socket { animation: pf-sock .8s cubic-bezier(.3,.8,.3,1) .35s both; }
#pf-splash .pf-anim .pf-spark { transform-origin: 39.5px 32px; animation: pf-spark .7s ease 1.05s both; }
#pf-splash .pf-anim .pf-pin:nth-child(3) { animation: pf-glow .5s ease 1.1s both; }
#pf-splash .pf-anim .pf-pin:nth-child(4) { animation: pf-glow .5s ease 1.2s both; }
#pf-splash .pf-anim .pf-pin:nth-child(5) { animation: pf-glow .5s ease 1.3s both; }
#pf-splash .pf-sname { font-size: clamp(2rem, 7vw, 2.8rem); font-weight: 800; letter-spacing: -.02em; color: #F8FAFC;
             animation: pf-up .6s ease 1.0s both; }
#pf-splash .pf-sname span { background: linear-gradient(90deg, #60A5FA, #22D3EE); -webkit-background-clip: text;
             background-clip: text; color: transparent; }
#pf-splash .pf-stag { color: #94A3B8; font-size: .8rem; letter-spacing: .3em; text-transform: uppercase; margin-top: -10px;
             animation: pf-up .6s ease 1.25s both; text-align: center; padding: 0 16px; }
#pf-splash .pf-bar { width: 180px; height: 3px; border-radius: 3px; background: #1E293B; overflow: hidden;
             animation: pf-up .4s ease 1.4s both; }
#pf-splash .pf-bar i { display: block; height: 100%; width: 100%; transform-origin: left;
             background: linear-gradient(90deg, #2563EB, #22D3EE); animation: pf-load 1.2s ease-in-out 1.5s both; }
@keyframes pf-pop { from { transform: scale(.3) rotate(-12deg); opacity: 0; } to { transform: none; opacity: 1; } }
@keyframes pf-plug { from { transform: translateX(-22px); opacity: 0; } to { transform: none; opacity: 1; } }
@keyframes pf-sock { from { transform: translateX(18px); opacity: 0; } to { transform: none; opacity: 1; } }
@keyframes pf-spark { 0% { transform: scale(0); opacity: 0; } 60% { transform: scale(1.8); opacity: 1; }
                      100% { transform: scale(1); opacity: 1; } }
@keyframes pf-glow { from { fill: #E0F2FE; } 50% { fill: #FDE68A; } to { fill: #E0F2FE; } }
@keyframes pf-ring { from { transform: scale(.7); opacity: .9; } to { transform: scale(1.35); opacity: 0; } }
@keyframes pf-up { from { transform: translateY(10px); opacity: 0; } to { transform: none; opacity: 1; } }
@keyframes pf-load { from { transform: scaleX(0); } to { transform: scaleX(1); } }
@keyframes pf-out { to { opacity: 0; visibility: hidden; } }
@media (prefers-reduced-motion: reduce) {
  #pf-splash, #pf-splash * { animation-duration: .01s !important; animation-delay: 0s !important; }
  #pf-splash { animation: pf-out .3s ease .8s forwards !important; }
}
"""


def splash_html() -> str:
    return (f'<div id="pf-splash" aria-hidden="true"><div class="pf-logo-wrap">{logo_svg(112, "s", animated=True)}</div>'
            f'<div class="pf-sname">Pin<span>Factor</span></div><div class="pf-stag">{TAGLINE}</div>'
            f'<div class="pf-bar"><i></i></div></div>')


def sidebar_html() -> str:
    return (f'<div class="pf-brand pf-side">{logo_svg(38, "side")}<div><div class="pf-name">Pin<span>Factor</span></div>'
            f'<div class="pf-tag">{TAGLINE}</div></div></div>')


def hero_html(pills: list[str]) -> str:
    pills_html = "".join(f'<span class="pill">{p}</span>' for p in pills)
    return (f'<div class="hero"><div class="pf-brand">{logo_svg(56, "hero")}<div><div class="pf-name">Pin<span>Factor</span>'
            f'</div><div class="pf-tag">{TAGLINE}</div></div><div class="pf-badge">Digi-Key API v4</div></div>'
            f'<div class="pf-title">{FULL_NAME}</div>'
            "<p>Matches connectors across manufacturers on the maximum available specification set, prices each part at "
            "the Digi-Key break closest to the target quantity, and computes manufacturer price factors per pin count.</p>"
            f"{pills_html}</div>")
