'use strict';
{
  const $ = selector => document.querySelector(selector);
  const {installation, user, role} = document.body.dataset;
  const key = `rose-sale:${installation}:${user}:walkthrough:${role}`;
  const dialog = $('#walkthrough');
  const offer = $('#walkthrough-offer');
  const reopen = $('#walkthrough-reopen');
  const steps = [...dialog.querySelectorAll('[data-walkthrough-step]')];
  const back = $('#walkthrough-back');
  const next = $('#walkthrough-next');
  let index = 0;

  function dismissOffer() {
    offer.hidden = true;
    try { localStorage.setItem(key, 'seen'); } catch { /* The tour remains optional without storage. */ }
  }

  function showStep() {
    steps.forEach((step, position) => { step.hidden = index !== position; });
    $('#walkthrough-progress').textContent = `Step ${index + 1} of ${steps.length}`;
    back.disabled = index === 0;
    next.textContent = index === steps.length - 1 ? 'Done' : 'Next';
    steps[index].querySelector('h3').focus();
  }

  function start() {
    index = 0;
    dialog.showModal();
    showStep();
  }

  try { offer.hidden = localStorage.getItem(key) === 'seen'; } catch { offer.hidden = false; }
  reopen.hidden = false;
  reopen.onclick = start;
  $('#walkthrough-start').onclick = start;
  $('#walkthrough-dismiss').onclick = () => { dismissOffer(); reopen.focus(); };
  $('#walkthrough-skip').onclick = () => dialog.close();
  back.onclick = () => { index--; showStep(); };
  next.onclick = () => {
    if (index === steps.length - 1) dialog.close();
    else { index++; showStep(); }
  };
  dialog.addEventListener('close', () => { dismissOffer(); reopen.focus(); });
}
