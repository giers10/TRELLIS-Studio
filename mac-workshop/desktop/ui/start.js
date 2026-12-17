const message = document.getElementById('status');
const options = document.getElementById('options');
const track = document.querySelector('.track');
window.failed = text => {
  message.textContent = text;
  options.hidden = false;
  track.hidden = true;
};
window.setupActions = origin => {
  for (const button of options.querySelectorAll('button')) {
    button.onclick = () => {
      if (button.dataset.action === 'retry') {
        message.textContent = 'Connecting to the local workspace…';
        options.hidden = true;
        track.hidden = false;
      }
      location.assign(origin + '/__desktop/' + button.dataset.action);
    };
  }
};
