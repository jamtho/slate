const colours = {
  Moss: '#556947', Lapis: '#365e97', Clay: '#ad5b42',
  Ochre: '#b88a30', Plum: '#78546f',
};
const palette = document.querySelector('#palette');
const choices = document.querySelector('#choices');
const send = document.querySelector('#send');
const statusLine = document.querySelector('#status');
let state = {};
let version;
let selected = 'Moss';

function display(name) {
  selected = Object.hasOwn(colours, name) ? name : 'Moss';
  document.documentElement.style.setProperty('--colour', colours[selected]);
  document.querySelector('#name').textContent = selected;
  document.querySelector('#hex').textContent = colours[selected].toUpperCase();
  for (const chip of palette.children) {
    chip.setAttribute('aria-pressed', String(chip.value === selected));
  }
}

function busy(value) {
  choices.disabled = value;
  send.disabled = value;
}

async function readState() {
  const response = await fetch('/_slate/state');
  if (!response.ok) throw new Error();
  state = await response.json() ?? {};
  version = response.headers.get('ETag');
  display(state.colour);
}

async function select(name) {
  busy(true);
  try {
    const response = await fetch('/_slate/state', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json', 'If-Match': version },
      body: JSON.stringify({ ...state, colour: name }),
    });
    if (response.status === 412) {
      await readState();
      statusLine.textContent = 'The palette changed elsewhere. Choose again.';
    } else {
      if (!response.ok) throw new Error();
      state = await response.json();
      version = response.headers.get('ETag');
      display(state.colour);
      statusLine.textContent = 'Choice saved.';
    }
  } catch {
    statusLine.textContent = 'Could not confirm the save. Reload to check your choice.';
  } finally {
    busy(false);
  }
}

for (const [name, hex] of Object.entries(colours)) {
  const chip = document.createElement('button');
  chip.type = 'button';
  chip.value = name;
  chip.title = name;
  chip.setAttribute('aria-label', name);
  chip.style.setProperty('--chip', hex);
  chip.addEventListener('click', () => select(name));
  palette.append(chip);
}

send.addEventListener('click', async () => {
  busy(true);
  try {
    const response = await fetch('/_slate/events', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ type: 'colour.selected', data: { name: selected, hex: colours[selected] } }),
    });
    if (!response.ok) throw new Error();
    statusLine.textContent = selected + ' sent to the agent inbox.';
  } catch {
    statusLine.textContent = 'Could not confirm delivery.';
  } finally {
    busy(false);
  }
});

readState().then(() => busy(false)).catch(() => {
  statusLine.textContent = 'Could not load the palette. Reload to try again.';
});
