const lapis = '#365E97';
const clay = '#AD5B42';
const slider = document.querySelector('#ratio');
const amounts = document.querySelector('#amounts');
const hex = document.querySelector('#hex');
const send = document.querySelector('#send');
const statusLine = document.querySelector('#status');
let state;
let version;

function mixColour(part) {
  const channels = [1, 3, 5].map(offset => {
    const a = parseInt(lapis.slice(offset, offset + 2), 16);
    const b = parseInt(clay.slice(offset, offset + 2), 16);
    return Math.round((a * (100 - part) + b * part) / 100).toString(16).padStart(2, '0');
  });
  return '#' + channels.join('').toUpperCase();
}

function render() {
  const part = slider.valueAsNumber;
  const result = mixColour(part);
  hex.textContent = result;
  document.documentElement.style.setProperty('--mix', result);
  amounts.value = (100 - part) + '% Lapis · ' + part + '% Clay';
  slider.setAttribute('aria-valuetext', amounts.value);
}

function busy(value) {
  slider.disabled = value;
  send.disabled = value;
}

async function load() {
  const response = await fetch('/_slate/state');
  if (!response.ok) throw new Error();
  state = await response.json() ?? {};
  version = response.headers.get('ETag');
  const part = state.lapisClay?.clayPercent;
  slider.value = Number.isInteger(part) && part >= 0 && part <= 100 ? part : 50;
  const pinned = state.lapisClayReference?.clayPercent;
  const hasReference = Number.isInteger(pinned) && pinned >= 0 && pinned <= 100;
  document.querySelector('figure').classList.toggle('comparing', hasReference);
  if (hasReference) {
    const colour = mixColour(pinned);
    document.documentElement.style.setProperty('--reference', colour);
    document.querySelector('#reference-hex').textContent = colour;
    document.querySelector('#reference-ratio').textContent = pinned + '% Clay';
  }
  render();
}

slider.addEventListener('input', () => {
  render();
  statusLine.textContent = '';
});

slider.addEventListener('change', async () => {
  busy(true);
  try {
    const response = await fetch('/_slate/state', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json', 'If-Match': version },
      body: JSON.stringify({ ...state, lapisClay: { clayPercent: slider.valueAsNumber } }),
    });
    if (response.status === 412) {
      await load();
      statusLine.textContent = 'The mix changed elsewhere. The latest blend is shown.';
    } else {
      if (!response.ok) throw new Error();
      state = await response.json();
      version = response.headers.get('ETag');
      statusLine.textContent = 'Blend saved.';
    }
  } catch {
    statusLine.textContent = 'Could not confirm the save. Reload to check the blend.';
  } finally {
    busy(false);
  }
});

send.addEventListener('click', async () => {
  busy(true);
  const part = slider.valueAsNumber;
  try {
    const response = await fetch('/_slate/events', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ type: 'colour.mixed', data: {
        lapis: { hex: lapis, percent: 100 - part },
        clay: { hex: clay, percent: part },
        hex: hex.textContent,
      } }),
    });
    if (!response.ok) throw new Error();
    statusLine.textContent = 'Mix sent to the agent inbox.';
  } catch {
    statusLine.textContent = 'Could not confirm delivery.';
  } finally {
    busy(false);
  }
});

load().then(() => busy(false)).catch(() => {
  statusLine.textContent = 'Could not load the blend. Reload to try again.';
});
