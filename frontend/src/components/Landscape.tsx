import { Link } from 'react-router-dom'

function Pine({ x, y, size }: { x: number; y: number; size: number }) {
  return (
    <g transform={`translate(${x} ${y}) scale(${size})`}>
      <path d="M-1 0V-20L-15-18L-7-29L-13-26L-6-39L-10-37L-4-49L-6-48L0-70L7-47L4-48L11-35L6-38L14-24L8-27L16-16L1-20V0Z" />
    </g>
  )
}

function Forest({ x, y, slope, color, count, scale }: {
  x: number; y: number; slope: number; color: string; count: number; scale: number
}) {
  return <g fill={color}>
    {Array.from({ length: count }, (_, i) => <Pine key={i} x={x + 9 * i}
      y={y + 9 * i * slope + 4 * Math.sin(i)} size={scale * (0.4 + 0.57 * Math.sin(13 * i + x) ** 2)} />)}
  </g>
}

export function Landscape() {
  return <aside className="landscape">
    <Link to="/" className="brand" aria-label="NovaKnowledge home">
      <svg width="33" height="33" viewBox="0 0 40 40" fill="currentColor" aria-hidden="true">
        {[0,90,180,270].map(a => <path key={a} transform={`rotate(${a} 20 20)`} d="M21 18L22 6Q23 1 29 1H39L21 18Z M24 18L39 4V11Q39 18 32 18Z"/>)}
      </svg>
      NovaKnowledge
    </Link>
    <div className="caption"><h2>Find clarity in<br/>what you know.</h2>

    </div>
    <svg aria-hidden="true" className="vista" viewBox="0 -120 660 830" preserveAspectRatio="none">
      <defs>
        <linearGradient id="mist" x2="0" y2="1"><stop stopColor="#e1ecdf" stopOpacity="0"/><stop offset=".58" stopColor="#f9e9c9"/></linearGradient>
        <linearGradient id="river" x2="0" y2="1"><stop stopColor="#ffe4b2"/><stop offset="1" stopColor="#77ada4"/></linearGradient>
        <linearGradient id="hill" x2="0" y2="1"><stop stopColor="#689f95"/><stop offset="1" stopColor="#a4c6b4"/></linearGradient>
        <filter id="paper"><feTurbulence type="fractalNoise" baseFrequency=".68" numOctaves="3" stitchTiles="stitch"/></filter>
      </defs>
      <path fill="url(#mist)" d="M0 0H660V540H0Z"/>
      <g transform="translate(76 0)">
      <g className="orbit" stroke="#799e8c" fill="none" strokeWidth=".95" opacity=".8">
        <circle cx="420" cy="335" r="207" strokeDasharray="2 6"/>
        <circle cx="420" cy="335" r="166"/>
        <path d="M420 102V244M254 335H590"/>
      </g>
      <path className="orbit" fill="#31695f" d="M420 115Q422 128 433 129Q422 130 420 143Q418 130 407 129Q418 128 420 115"/>
      <circle cx="420" cy="335" r="98" fill="#ef955c"/>
      </g>
      <g className="birds" transform="translate(-33 33)" fill="none" stroke="#234e49" strokeWidth="2.4" strokeLinecap="round">
        <path d="M240 251q12 -2 20 5q4 -10 16 -12M279 219q10 -2 16 5q6 -9 15 -10M204 224q8 -1 12 3q4 -7 12 -8"/>
      </g>
      <path fill="#becab1" d="M0 342L132 307L184 330L307 281L370 326L393 320L443 352L660 272V540H0Z"/>
      <path fill="#8cb5a6" d="M0 289L91 311L136 335L176 343L210 355L249 351L294 371L380 378L564 305L617 315L660 301V540H0Z"/>
      <path fill="url(#hill)" d="M0 359L136 326L230 368L314 404L358 394L424 389L459 367L520 355L606 295L660 282V525H0Z"/>
      <path fill="#487f77" d="M0 309Q46 293 121 347T260 402L363 446H0Z"/>
      <path fill="#39746d" d="M660 339L575 368L533 399L461 411L400 436L283 458H660Z"/>
      <path fill="url(#river)" d="M0 439H660V710H0Z"/>
      <g stroke="#fff1ce" opacity=".84" strokeLinecap="round">
        {Array.from({length:38},(_,i)=><path key={i} d={`M${362 + 51*Math.sin(i*7)} ${441+i*3.6}h${7+38*Math.cos(i)**2}`} />)}
      </g>
      <Forest x={-2} y={378} count={31} slope={0.34} scale={0.81} color="#215f59"/>
      <path fill="#215f59" d="M0 349L286 448L352 471L0 499Z"/>
      <Forest x={436} y={474} count={28} slope={-0.33} scale={0.92} color="#225553"/>
      <path fill="#225553" d="M403 466L660 374V519L368 484Z"/>
      <Forest x={-4} y={459} count={30} slope={0.31} scale={1.6} color="#134c47"/>
      <path fill="#134c47" d="M0 427Q94 433 198 502L301 531L390 550L89 606L0 619Z"/>
      <Forest x={424} y={605} count={28} slope={-0.54} scale={1.6} color="#123e3b"/>
      <path fill="#123e3b" d="M660 443L495 529L409 583L222 636L660 679Z"/>
      <path fill="#0a3334" d="M0 494Q170 557 338 651L660 708V710H0Z"/>
      <Forest x={-10} y={550} count={26} slope={0.4} scale={2.25} color="#0a3334"/>
      <path fill="#092e30" d="M660 528L304 673L125 710H660Z"/>
      <Forest x={340} y={675} count={37} slope={-0.38} scale={2.35} color="#092e30"/>
      <rect width="660" height="710" opacity=".15" filter="url(#paper)" style={{mixBlendMode:'multiply'}}/>
    </svg>
  </aside>
}
