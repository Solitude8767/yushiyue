// Local, hand-drawn stroke icons; no remote fonts or assets.
const paths = {
  key: 'M13.6 11.1a5.6 5.6 0 1 0-3.8-3.8L2 15v5h5v-3h3v-3l3.6-2.9Z M17 6h.01',
  link: 'M9 15l6-6M7.6 10.5l-3.3 3.3a4.5 4.5 0 0 0 6.4 6.4l3.4-3.4M16.5 13.5l3.2-3.3a4.5 4.5 0 0 0-6.4-6.4L10 7.2',
  clipboard:
    'M8 5H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-3 M8 3h8v4H8z M8 12h8M8 16h5',
  home: 'M3 4h7v7H3z M14 4h7v4h-7z M3 15h7v5H3z M14 12h7v8h-7z',
  add: 'M5 12h14 M12 5v14',
  calendar:
    'M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2 M7 3v4 M17 3v4 M3 10h18 M12 13v5 M9.5 15.5h5',
  tasks: 'M4 6l2 2 3-4 M12 6h9 M4 13l2 2 3-4 M12 13h9 M4 20h5 M12 20h9',
  history: 'M3 5v5h5 M3.4 10A9 9 0 1 1 5 18 M12 7v5l3 2',
  templates: 'M6 4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v17l-6-4-6 4z M9.5 8h5',
  logs: 'M5 3h10l5 5v13H5z M14 3v6h6 M9 13h7 M9 17h5',
  settings: 'M3 6h9 M16 6h5 M3 12h3 M10 12h11 M3 18h11 M18 18h3 M12 4v4h4V4z M6 10v4h4v-4z M14 16v4h4v-4z',
  clock: 'M21 12A9 9 0 1 1 3 12a9 9 0 1 1 18 0 M12 6v6l4 2',
  moon: 'M20.6 14A9 9 0 0 1 10 3.3 9 9 0 1 0 20.6 14Z',
  sun: 'M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0 M12 2v2 M12 20v2 M2 12h2 M20 12h2 M5 5l1.4 1.4 M17.6 17.6 19 19 M5 19l1.4-1.4 M17.6 6.4 19 5',
  close: 'M6 6l12 12 M6 18 18 6',
  exit: 'M10 4H4v16h6 M9 12h12 M16 7l5 5-5 5',
  check: 'M4 12l5 5L20 6',
  ok: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M8 12l3 3 5-6',
  warn: 'M12 3 2 20h20L12 3z M12 9v4 M12 16v.3',
  info: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 11v5 M12 7.5v.5',
  arrow: 'M4 12h16 M14 6l6 6-6 6',
  right: 'M9 5l7 7-7 7',
  minus: 'M5 12h14',
  download: 'M12 3v12 M7 10l5 5 5-5 M4 15v5h16v-5',
  upload: 'M12 16V4 M7 9l5-5 5 5 M4 15v5h16v-5',
  refresh: 'M20 4v6h-6 M4 20v-6h6 M20 10A8 8 0 0 0 5 8 M4 14a8 8 0 0 0 15 2',
  trash: 'M3 6h18 M6 6l1 15h10l1-15 M9 6V3h6v3 M10 10v7 M14 10v7',
  stop: 'M6 5h12a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z',
  edit: 'M4 16 16 4l4 4L8 20H4z M13 7l4 4 M13 20h8',
  play: 'M7 4v16l13-8z',
  court: 'M3 5h18v14H3z M8 5v14 M16 5v14 M3 12h5 M16 12h5 M12 4v16',
  eye: 'M2 12q10-15 20 0-10 15-20 0 M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
  hide: 'M3 3l18 18 M5 8q-2 2-3 4 6 9 14 5 M9 6q7-2 13 6l-3 4',
  monitor: 'M3 4h18v13H3z M12 17v4 M8 21h8',
  tray: 'M4 15v5h16v-5 M12 4v11 M8 11l4 4 4-4',
  folder: 'M3 5h6l2 2h10v12H3z M3 10h18',
  pin: 'M12 21c-2-2-7-7-7-12a7 7 0 0 1 14 0c0 5-5 10-7 12z M14 9a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
  chart: 'M5 20v-6 M12 20V4 M19 20V9',
  star: 'M12 3l2.8 5.6 6.2.9-4.5 4.4 1 6.1-5.5-3-5.5 3 1-6.1L3 9.5l6.2-.9z',
}
export function icon(name, size = 18) {
  return (
    '<svg class="ic" viewBox="0 0 24 24" width="' +
    size +
    '" height="' +
    size +
    '" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.75" aria-hidden="true"><path d="' +
    paths[name] +
    '"/></svg>'
  )
}
export const logo =
  '<svg viewBox="0 0 44 44" width="42" height="42" aria-hidden="true"><rect x="1" y="1" width="42" height="42" rx="13" fill="#d5f773"/><g transform="rotate(38 22 22)" fill="#153f31"><path d="M10 11q2-5 7-1l3 14h-3zm8-1q4-5 8 0l-2 14h-4zm9 0q5-4 7 1l-7 13h-3z M17 26h10v3H17zm.3 4.7h9.4a4.8 4.8 0 0 1-9.4 0"/></g></svg>'
// Original vector court seen in perspective, with a single shuttle trajectory.
export const courtArt =
  '<svg class="court-art" viewBox="0 0 410 258" fill="none" aria-hidden="true">' +
  '<g transform="translate(91 20) rotate(-17 160 118) skewX(13)"><rect x="12" y="12" width="306" height="170" rx="2" fill="#4fa877" fill-opacity=".30" stroke="#a6e8b2" stroke-width="1.6"/>' +
  '<path d="M12 26H318 M12 168H318 M40 12V182 M290 12V182 M125 12V182 M205 12V182 M12 97H125 M205 97H318" stroke="#a6e8b2" stroke-opacity=".85" stroke-width="1.2"/>' +
  '<path d="M165 12V182" stroke="#102e26" stroke-width="5"/><path d="M165 12l-11-25V157l11 25Z" fill="#75b98d" fill-opacity=".35" stroke="#d9f6c1" stroke-width="1.4"/></g>' +
  '<path d="M18 218C70 104 182 14 275 74C315 100 321 137 317 163" stroke="#d4fb7d" opacity=".76" stroke-width="1.8" stroke-dasharray="4 7" stroke-linecap="round"/>' +
  '<g transform="translate(318 164) rotate(17)"><circle r="14" stroke="#dbff86" opacity=".5"/><circle r="5" fill="#d9fc83"/></g>' +
  '<g transform="translate(198 38) rotate(47)" fill="#f4ffda"><path d="M-12 -10l5-3 5 15h-4zm6-4h6L1 2h-3zm7 0h6L4 2H1zm7 1 5 3-6 12H4z M-5 4H7v3H-5zm0 5H7A6 6 0 0 1-5 9"/></g></svg>'
