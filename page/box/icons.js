// The few signs the box package draws, as SVG in the stroke of their own icons.

const svg = (size, inside) => {
  const holder = document.createElement("template");
  holder.innerHTML = `<svg viewBox="0 0 ${size} ${size}" width="${size}" height="${size}" fill="none" stroke="currentColor"
    stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${inside}</svg>`;
  return holder.content.firstElementChild;
};

export const icons = {
  /** The agent: two four-pointed stars. */
  agent: () => svg(16, `<path fill="currentColor" stroke="none" d="M6.4 2.2c.3 0 .5.2.6.5l.8 2.4c.2.7.7 1.2 1.4 1.4l2.4.8c.6.2.6 1 0 1.2l-2.4.8c-.7.2-1.2.7-1.4 1.4L7 13.1c-.2.6-1 .6-1.2 0L5 10.7c-.2-.7-.7-1.2-1.4-1.4L1.2 8.5c-.6-.2-.6-1 0-1.2l2.4-.8C4.3 6.3 4.8 5.8 5 5.1l.8-2.4c.1-.3.3-.5.6-.5Z"/>
    <path fill="currentColor" stroke="none" d="M12.6 1c.2 0 .3.1.4.3l.3.9c.1.3.3.5.6.6l.9.3c.4.1.4.6 0 .7l-.9.3c-.3.1-.5.3-.6.6l-.3.9c-.1.4-.7.4-.8 0l-.3-.9c-.1-.3-.3-.5-.6-.6l-.9-.3c-.4-.1-.4-.6 0-.7l.9-.3c.3-.1.5-.3.6-.6l.3-.9c.1-.2.2-.3.4-.3Z"/>`),
  /** How far the agent is: a track and the part that is done. */
  ring: () => svg(40, `<circle class="track" cx="20" cy="20" r="16.5" pathLength="100"/>
    <circle class="done" cx="20" cy="20" r="16.5" pathLength="100" stroke-dasharray="100" transform="rotate(-90 20 20)"/>`),
  more: () => svg(16, `<g fill="currentColor" stroke="none"><circle cx="3.5" cy="8" r="1.3"/><circle cx="8" cy="8" r="1.3"/><circle cx="12.5" cy="8" r="1.3"/></g>`),
  /** A window with its right part marked: the chat at the side. */
  dock: () => svg(16, `<rect x="2" y="2.7" width="12" height="10.6" rx="1.8"/><path d="M9.7 2.7v10.6"/>`),
  /** A window with a card on it: the chat over the page. */
  float: () => svg(16, `<path d="M14 6V4.5a1.8 1.8 0 0 0-1.8-1.8H3.8A1.8 1.8 0 0 0 2 4.5v7a1.8 1.8 0 0 0 1.8 1.8H6"/><rect x="8.3" y="8" width="6" height="5.5" rx="1.2"/>`),
};
