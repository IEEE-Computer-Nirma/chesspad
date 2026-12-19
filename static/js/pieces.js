// Luxury handcrafted carved black-and-white inline SVG chess pieces
(function ensurePieceDefs() {
  if (typeof document === 'undefined') return;
  const inject = () => {
    if (document.getElementById('cp-piece-defs')) return;
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.id = 'cp-piece-defs';
    svg.setAttribute('aria-hidden', 'true');
    svg.style.cssText = 'position:absolute;width:0;height:0;overflow:hidden;pointer-events:none;';
    svg.innerHTML = `
      <defs>
        <linearGradient id="cp-w-body" x1="15%" y1="5%" x2="85%" y2="95%">
          <stop offset="0%" stop-color="#FFFFFF"/>
          <stop offset="55%" stop-color="#F7F1E6"/>
          <stop offset="100%" stop-color="#DFD0B8"/>
        </linearGradient>
        <linearGradient id="cp-w-shade" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stop-color="#F2E9D8"/>
          <stop offset="100%" stop-color="#CBB89B"/>
        </linearGradient>
        <linearGradient id="cp-b-body" x1="15%" y1="5%" x2="85%" y2="95%">
          <stop offset="0%" stop-color="#3B3431"/>
          <stop offset="48%" stop-color="#211D1B"/>
          <stop offset="100%" stop-color="#0E0C0B"/>
        </linearGradient>
        <linearGradient id="cp-b-shade" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stop-color="#2D2724"/>
          <stop offset="100%" stop-color="#090807"/>
        </linearGradient>
        <filter id="cp-piece-shadow" x="-15%" y="-10%" width="130%" height="130%">
          <feDropShadow dx="0" dy="1.4" stdDeviation="1.1" flood-color="#120E0D" flood-opacity="0.32"/>
        </filter>
      </defs>
    `;
    (document.body || document.documentElement).appendChild(svg);
  };
  if (document.body) inject();
  else document.addEventListener('DOMContentLoaded', inject);
})();

const PIECE_SVGS = {
  wP: `<svg viewBox="0 0 45 45" filter="url(#cp-piece-shadow)">
    <g stroke="#211D1B" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">
      <path d="M11 39.5h23v-2.8c0-.8-.7-1.5-1.5-1.5h-20c-.8 0-1.5.7-1.5 1.5v2.8z" fill="url(#cp-w-shade)"/>
      <path d="M13.5 35.2c1.2-3.4 3.5-5.6 5.2-7.2.4-.4.6-.9.6-1.5 0-1.3-.9-2.2-1.9-2.9-1.5-1-2.4-2.5-2.4-4.3 0-2.1 1.3-3.9 3.2-4.8-.5-.7-.8-1.5-.8-2.4 0-2.8 2.3-5.1 5.1-5.1s5.1 2.3 5.1 5.1c0 .9-.3 1.7-.8 2.4 1.9.9 3.2 2.7 3.2 4.8 0 1.8-.9 3.3-2.4 4.3-1 .7-1.9 1.6-1.9 2.9 0 .6.2 1.1.6 1.5 1.7 1.6 4 3.8 5.2 7.2H13.5z" fill="url(#cp-w-body)"/>
      <path d="M16.5 23.2h12" fill="none" stroke-width="1.15"/>
      <path d="M18.2 27.6h8.6" fill="none" stroke-width="1.1"/>
      <path d="M20.2 10.2c.6-.9 1.6-1.4 2.6-1.4" fill="none" stroke="#FFFFFF" stroke-width="1.2"/>
      <path d="M15.5 34.4c1.1-2.4 2.6-4.1 4.1-5.5" fill="none" stroke="#FFFFFF" stroke-width="1.1" opacity="0.85"/>
    </g>
  </svg>`,

  bP: `<svg viewBox="0 0 45 45" filter="url(#cp-piece-shadow)">
    <g stroke="#0C0A09" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">
      <path d="M11 39.5h23v-2.8c0-.8-.7-1.5-1.5-1.5h-20c-.8 0-1.5.7-1.5 1.5v2.8z" fill="url(#cp-b-shade)"/>
      <path d="M13.5 35.2c1.2-3.4 3.5-5.6 5.2-7.2.4-.4.6-.9.6-1.5 0-1.3-.9-2.2-1.9-2.9-1.5-1-2.4-2.5-2.4-4.3 0-2.1 1.3-3.9 3.2-4.8-.5-.7-.8-1.5-.8-2.4 0-2.8 2.3-5.1 5.1-5.1s5.1 2.3 5.1 5.1c0 .9-.3 1.7-.8 2.4 1.9.9 3.2 2.7 3.2 4.8 0 1.8-.9 3.3-2.4 4.3-1 .7-1.9 1.6-1.9 2.9 0 .6.2 1.1.6 1.5 1.7 1.6 4 3.8 5.2 7.2H13.5z" fill="url(#cp-b-body)"/>
      <path d="M16.5 23.2h12M18.2 27.6h8.6M13.2 36.8h18.6" fill="none" stroke="#E2D1B5" stroke-width="1" opacity="0.52"/>
      <path d="M20.2 10.2c.6-.9 1.6-1.4 2.6-1.4" fill="none" stroke="#F2E9D8" stroke-width="1.15" opacity="0.48"/>
      <path d="M15.8 34.2c1-2.2 2.4-3.8 3.8-5.2" fill="none" stroke="#F2E9D8" stroke-width="1" opacity="0.32"/>
    </g>
  </svg>`,

  wR: `<svg viewBox="0 0 45 45" filter="url(#cp-piece-shadow)">
    <g stroke="#211D1B" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">
      <path d="M9.5 39.5h26v-3.2H9.5v3.2z" fill="url(#cp-w-shade)"/>
      <path d="M12 36.3v-3.5h21v3.5H12z" fill="url(#cp-w-body)"/>
      <path d="M13.5 32.8l1.6-2.5h14.8l1.6 2.5H13.5z" fill="url(#cp-w-shade)"/>
      <path d="M15.1 30.3V17.2h14.8v13.1H15.1z" fill="url(#cp-w-body)"/>
      <path d="M15.1 17.2l-3.6-3.2h22l-3.6 3.2H15.1z" fill="url(#cp-w-shade)"/>
      <path d="M11.5 14V8.5h4.2v2.4h4.5V8.5h4.6v2.4h4.5V8.5h4.2V14H11.5z" fill="url(#cp-w-body)"/>
      <path d="M17.5 21.5h10M17.5 25.8h10" fill="none" stroke-width="0.95" opacity="0.45"/>
      <path d="M17.2 18.2v11" fill="none" stroke="#FFFFFF" stroke-width="1.15" opacity="0.85"/>
    </g>
  </svg>`,

  bR: `<svg viewBox="0 0 45 45" filter="url(#cp-piece-shadow)">
    <g stroke="#0C0A09" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">
      <path d="M9.5 39.5h26v-3.2H9.5v3.2z" fill="url(#cp-b-shade)"/>
      <path d="M12 36.3v-3.5h21v3.5H12z" fill="url(#cp-b-body)"/>
      <path d="M13.5 32.8l1.6-2.5h14.8l1.6 2.5H13.5z" fill="url(#cp-b-shade)"/>
      <path d="M15.1 30.3V17.2h14.8v13.1H15.1z" fill="url(#cp-b-body)"/>
      <path d="M15.1 17.2l-3.6-3.2h22l-3.6 3.2H15.1z" fill="url(#cp-b-shade)"/>
      <path d="M11.5 14V8.5h4.2v2.4h4.5V8.5h4.6v2.4h4.5V8.5h4.2V14H11.5z" fill="url(#cp-b-body)"/>
      <path d="M12.2 36.3h20.6M13.8 32.8h17.4M15.4 30.3h14.2M15.4 17.2h14.2M12 14h21" fill="none" stroke="#E2D1B5" stroke-width="0.95" opacity="0.52"/>
      <path d="M17.2 18.4v10.6" fill="none" stroke="#F2E9D8" stroke-width="1.05" opacity="0.34"/>
    </g>
  </svg>`,

  wN: `<svg viewBox="0 0 45 45" filter="url(#cp-piece-shadow)">
    <g stroke="#211D1B" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">
      <path d="M10.5 39.5h25v-3.1c0-.8-.6-1.4-1.4-1.4H11.9c-.8 0-1.4.6-1.4 1.4v3.1z" fill="url(#cp-w-shade)"/>
      <path d="M13 35c1.5-8.2 9.2-8.4 8.2-18.8 0 0 3.2-2.2 3.8-4.7 0 0 1.3-2.5.4-4-1.5.7-2.6 2.3-2.6 2.3h-2.1s-1.5-2.7-2.7-2.1c-.4 1-.3 2.1.3 3-1 1.4-2.8 3.2-2.8 3.2s-5.7 9.4-5.7 11.4c0 4.2 2.8 3.6 3.7 3.6.9-.6.1-1.9.8-1.9 1.2 0-.6 2.1.4 2.9 1.9.4 2-1.8 4.6-3.7 2.2-1.6 6.7-5.1 6.7-7.8" fill="url(#cp-w-body)"/>
      <path d="M21.2 16.2c-1 10.4-8.7 10.6-10.2 18.8h22.5c.6-17.6-4.2-24.2-13.7-26.2 1.2 1.4 1.4 4.2 1.4 7.4z" fill="url(#cp-w-body)"/>
      <path d="M25.5 11.2c4.4 2.2 7.2 7.6 7.4 18.4M27.4 14.5c2.6 2.4 4 6.5 4.2 13.8M25 18.4c1.6 2.2 2.6 5.2 2.8 9.6" fill="none" stroke="#9B795F" stroke-width="1.05" opacity="0.72"/>
      <path d="M13.5 34.4c1.3-5.2 5.4-7.4 7.8-11.2" fill="none" stroke="#FFFFFF" stroke-width="1.15" opacity="0.85"/>
      <circle cx="15.2" cy="15.6" r="0.9" fill="#211D1B"/>
      <path d="M11.6 25.4c.5-.2.9.2.8.8" fill="none" stroke="#211D1B" stroke-width="1.1"/>
    </g>
  </svg>`,

  bN: `<svg viewBox="0 0 45 45" filter="url(#cp-piece-shadow)">
    <g stroke="#0C0A09" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">
      <path d="M10.5 39.5h25v-3.1c0-.8-.6-1.4-1.4-1.4H11.9c-.8 0-1.4.6-1.4 1.4v3.1z" fill="url(#cp-b-shade)"/>
      <path d="M13 35c1.5-8.2 9.2-8.4 8.2-18.8 0 0 3.2-2.2 3.8-4.7 0 0 1.3-2.5.4-4-1.5.7-2.6 2.3-2.6 2.3h-2.1s-1.5-2.7-2.7-2.1c-.4 1-.3 2.1.3 3-1 1.4-2.8 3.2-2.8 3.2s-5.7 9.4-5.7 11.4c0 4.2 2.8 3.6 3.7 3.6.9-.6.1-1.9.8-1.9 1.2 0-.6 2.1.4 2.9 1.9.4 2-1.8 4.6-3.7 2.2-1.6 6.7-5.1 6.7-7.8" fill="url(#cp-b-body)"/>
      <path d="M21.2 16.2c-1 10.4-8.7 10.6-10.2 18.8h22.5c.6-17.6-4.2-24.2-13.7-26.2 1.2 1.4 1.4 4.2 1.4 7.4z" fill="url(#cp-b-body)"/>
      <path d="M25.5 11.2c4.4 2.2 7.2 7.6 7.4 18.4M27.4 14.5c2.6 2.4 4 6.5 4.2 13.8M25 18.4c1.6 2.2 2.6 5.2 2.8 9.6" fill="none" stroke="#E2D1B5" stroke-width="1" opacity="0.52"/>
      <path d="M13.5 34.4c1.3-5.2 5.4-7.4 7.8-11.2M12 36.7h22" fill="none" stroke="#F2E9D8" stroke-width="1" opacity="0.38"/>
      <circle cx="15.2" cy="15.6" r="0.95" fill="#F2E9D8" stroke="none"/>
      <path d="M11.6 25.4c.5-.2.9.2.8.8" fill="none" stroke="#E2D1B5" stroke-width="1"/>
    </g>
  </svg>`,

  wB: `<svg viewBox="0 0 45 45" filter="url(#cp-piece-shadow)">
    <g stroke="#211D1B" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">
      <path d="M9.5 37.5c3.4-1 10 .4 13-1.8 3 2.2 9.6.8 13 1.8 0 0 1.6.5 2.8 1.8-.6.9-1.5.9-2.8.5-3.4-.9-10 .4-13-1-3 1.4-9.6.1-13 1-1.3.4-2.2.4-2.8-.5 1.2-1.3 2.8-1.8 2.8-1.8z" fill="url(#cp-w-shade)"/>
      <path d="M15 33.2c2.5 2.2 12.5 2.2 15 0 .5-1.5 0-2.2 0-2.2 0-2.3-2.5-3.8-2.5-3.8 5.4-1.6 5.8-11.6-5-15.7-10.8 4.1-10.4 14.1-5 15.7 0 0-2.5 1.5-2.5 3.8 0 0-.5.7 0 2.2z" fill="url(#cp-w-body)"/>
      <circle cx="22.5" cy="8.5" r="2.4" fill="url(#cp-w-body)"/>
      <path d="M17.4 26.8h10.2M15.4 30.4h14.2M22.5 16v5.2M19.9 18.6h5.2" fill="none" stroke-width="1.2"/>
      <path d="M18.2 15.2c-1.8 2.2-2.6 5.2-2.1 8.2" fill="none" stroke="#FFFFFF" stroke-width="1.15" opacity="0.85"/>
    </g>
  </svg>`,

  bB: `<svg viewBox="0 0 45 45" filter="url(#cp-piece-shadow)">
    <g stroke="#0C0A09" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">
      <path d="M9.5 37.5c3.4-1 10 .4 13-1.8 3 2.2 9.6.8 13 1.8 0 0 1.6.5 2.8 1.8-.6.9-1.5.9-2.8.5-3.4-.9-10 .4-13-1-3 1.4-9.6.1-13 1-1.3.4-2.2.4-2.8-.5 1.2-1.3 2.8-1.8 2.8-1.8z" fill="url(#cp-b-shade)"/>
      <path d="M15 33.2c2.5 2.2 12.5 2.2 15 0 .5-1.5 0-2.2 0-2.2 0-2.3-2.5-3.8-2.5-3.8 5.4-1.6 5.8-11.6-5-15.7-10.8 4.1-10.4 14.1-5 15.7 0 0-2.5 1.5-2.5 3.8 0 0-.5.7 0 2.2z" fill="url(#cp-b-body)"/>
      <circle cx="22.5" cy="8.5" r="2.4" fill="url(#cp-b-body)"/>
      <path d="M17.4 26.8h10.2M15.4 30.4h14.2M22.5 16v5.2M19.9 18.6h5.2" fill="none" stroke="#E2D1B5" stroke-width="1.15" opacity="0.62"/>
      <path d="M18.2 15.2c-1.8 2.2-2.6 5.2-2.1 8.2" fill="none" stroke="#F2E9D8" stroke-width="1" opacity="0.34"/>
    </g>
  </svg>`,

  wQ: `<svg viewBox="0 0 45 45" filter="url(#cp-piece-shadow)">
    <g stroke="#211D1B" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">
      <circle cx="6.2" cy="12.2" r="2.2" fill="url(#cp-w-body)"/>
      <circle cx="14.1" cy="9.2" r="2.2" fill="url(#cp-w-body)"/>
      <circle cx="22.5" cy="8" r="2.3" fill="url(#cp-w-body)"/>
      <circle cx="30.9" cy="9.2" r="2.2" fill="url(#cp-w-body)"/>
      <circle cx="38.8" cy="12.2" r="2.2" fill="url(#cp-w-body)"/>
      <path d="M9.5 26.5c8.2-1.4 17.8-1.4 26 0l2.3-12-6.8 10.6-.4-13.6-5.1 13.1-3-14.2-3 14.2-5.1-13.1-.4 13.6L7.2 14.5l2.3 12z" fill="url(#cp-w-body)"/>
      <path d="M9.5 26.5c0 2 1.4 2 2.4 3.8.9 1.4.9 1.1.4 3.3-1.4.9-1.4 2.4-1.4 2.4-1.4 1.4.5 2.4.5 2.4 6.2 1 16 1 22.2 0 0 0 1.5-1 .1-2.4 0 0 .4-1.5-1-2.4-.5-2.2-.5-1.9.4-3.3 1-1.8 2.4-1.8 2.4-3.8-8.2-1.4-17.8-1.4-26 0z" fill="url(#cp-w-shade)"/>
      <path d="M11.8 30.2c3.5-.9 17.9-.9 21.4 0M12.3 33.6c5.8-.9 14.6-.9 20.4 0M12.5 36.8c6.2.8 13.8.8 20 0" fill="none" stroke-width="1.05"/>
    </g>
  </svg>`,

  bQ: `<svg viewBox="0 0 45 45" filter="url(#cp-piece-shadow)">
    <g stroke="#0C0A09" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">
      <circle cx="6.2" cy="12.2" r="2.2" fill="url(#cp-b-body)"/>
      <circle cx="14.1" cy="9.2" r="2.2" fill="url(#cp-b-body)"/>
      <circle cx="22.5" cy="8" r="2.3" fill="url(#cp-b-body)"/>
      <circle cx="30.9" cy="9.2" r="2.2" fill="url(#cp-b-body)"/>
      <circle cx="38.8" cy="12.2" r="2.2" fill="url(#cp-b-body)"/>
      <path d="M9.5 26.5c8.2-1.4 17.8-1.4 26 0l2.3-12-6.8 10.6-.4-13.6-5.1 13.1-3-14.2-3 14.2-5.1-13.1-.4 13.6L7.2 14.5l2.3 12z" fill="url(#cp-b-body)"/>
      <path d="M9.5 26.5c0 2 1.4 2 2.4 3.8.9 1.4.9 1.1.4 3.3-1.4.9-1.4 2.4-1.4 2.4-1.4 1.4.5 2.4.5 2.4 6.2 1 16 1 22.2 0 0 0 1.5-1 .1-2.4 0 0 .4-1.5-1-2.4-.5-2.2-.5-1.9.4-3.3 1-1.8 2.4-1.8 2.4-3.8-8.2-1.4-17.8-1.4-26 0z" fill="url(#cp-b-shade)"/>
      <path d="M11.8 30.2c3.5-.9 17.9-.9 21.4 0M12.3 33.6c5.8-.9 14.6-.9 20.4 0M12.5 36.8c6.2.8 13.8.8 20 0" fill="none" stroke="#E2D1B5" stroke-width="1" opacity="0.56"/>
      <path d="M10.4 25.4l1.5-8.4" fill="none" stroke="#F2E9D8" stroke-width="0.95" opacity="0.32"/>
    </g>
  </svg>`,

  wK: `<svg viewBox="0 0 45 45" filter="url(#cp-piece-shadow)">
    <g stroke="#211D1B" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">
      <path d="M22.5 11.4V5.8M19.8 8.2h5.4" fill="none" stroke-width="1.6"/>
      <path d="M22.5 25s4.3-7.3 2.9-10.3c0 0-1-2.4-2.9-2.4s-2.9 2.4-2.9 2.4c-1.4 3 2.9 10.3 2.9 10.3z" fill="url(#cp-w-body)"/>
      <path d="M11.6 37.2c5.4 3.3 16.4 3.3 21.8 0v-6.8s8.8-4.4 5.8-10.3c-3.9-6.3-13.2-3.4-15.7 3.9v3.4-3.4c-3.4-7.3-12.7-10.2-15.7-3.9-2.9 5.9 4.8 9.8 4.8 9.8v7.3z" fill="url(#cp-w-body)"/>
      <path d="M11.6 30.2c5.4-2.8 16.4-2.8 21.8 0M11.6 33.7c5.4-2.8 16.4-2.8 21.8 0M11.6 37.2c5.4-2.8 16.4-2.8 21.8 0" fill="none" stroke-width="1.15"/>
      <path d="M10.2 21.5c1.2-2.2 3.4-3.4 5.8-3.4" fill="none" stroke="#FFFFFF" stroke-width="1.15" opacity="0.85"/>
    </g>
  </svg>`,

  bK: `<svg viewBox="0 0 45 45" filter="url(#cp-piece-shadow)">
    <g stroke="#0C0A09" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">
      <path d="M22.5 11.4V5.8M19.8 8.2h5.4" fill="none" stroke="#211D1B" stroke-width="2.4"/>
      <path d="M22.5 11.4V5.8M19.8 8.2h5.4" fill="none" stroke="#E2D1B5" stroke-width="1.15" opacity="0.85"/>
      <path d="M22.5 25s4.3-7.3 2.9-10.3c0 0-1-2.4-2.9-2.4s-2.9 2.4-2.9 2.4c-1.4 3 2.9 10.3 2.9 10.3z" fill="url(#cp-b-body)"/>
      <path d="M11.6 37.2c5.4 3.3 16.4 3.3 21.8 0v-6.8s8.8-4.4 5.8-10.3c-3.9-6.3-13.2-3.4-15.7 3.9v3.4-3.4c-3.4-7.3-12.7-10.2-15.7-3.9-2.9 5.9 4.8 9.8 4.8 9.8v7.3z" fill="url(#cp-b-body)"/>
      <path d="M11.6 30.2c5.4-2.8 16.4-2.8 21.8 0M11.6 33.7c5.4-2.8 16.4-2.8 21.8 0M11.6 37.2c5.4-2.8 16.4-2.8 21.8 0" fill="none" stroke="#E2D1B5" stroke-width="1.05" opacity="0.56"/>
      <path d="M10.2 21.5c1.2-2.2 3.4-3.4 5.8-3.4" fill="none" stroke="#F2E9D8" stroke-width="1" opacity="0.34"/>
    </g>
  </svg>`
};

function fenCharToPieceKey(ch) {
  const color = ch === ch.toUpperCase() ? 'w' : 'b';
  return color + ch.toUpperCase();
}
