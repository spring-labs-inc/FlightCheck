let activeCopyTooltip;
let copyTooltipTimer;

function showCopyTooltip(button) {
  activeCopyTooltip?.remove();
  clearTimeout(copyTooltipTimer);

  const tooltip = document.createElement('span');
  tooltip.className = 'copy-tooltip';
  tooltip.textContent = 'Copied to clipboard';
  tooltip.setAttribute('aria-hidden', 'true');
  document.body.append(tooltip);

  const bounds = button.getBoundingClientRect();
  const left = bounds.left + (bounds.width - tooltip.offsetWidth) / 2;
  tooltip.style.left = `${Math.max(8, Math.min(left, window.innerWidth - tooltip.offsetWidth - 8))}px`;
  const above = bounds.top - tooltip.offsetHeight - 8;
  tooltip.style.top = `${above >= 8 ? above : bounds.bottom + 8}px`;

  activeCopyTooltip = tooltip;
  copyTooltipTimer = setTimeout(() => tooltip.remove(), 1800);
}

document.addEventListener('click', async (event) => {
  const button = event.target.closest('.copy-code, .inline-copy');
  if (!button) return;

  const code = button.dataset.copyTarget
    ? document.getElementById(button.dataset.copyTarget)
    : button.querySelector('code');
  if (!code) return;

  const feedback = document.querySelector('.copy-feedback');
  try {
    await navigator.clipboard.writeText(code.textContent);
    if (button.classList.contains('copy-code')) button.textContent = 'Copied';
    if (button.classList.contains('inline-copy')) showCopyTooltip(button);
    button.classList.add('copied');
    if (feedback) feedback.textContent = 'Copied to clipboard';
    setTimeout(() => {
      if (button.classList.contains('copy-code')) button.textContent = 'Copy';
      button.classList.remove('copied');
    }, 1800);
  } catch {
    const range = document.createRange();
    range.selectNodeContents(code);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    if (feedback) feedback.textContent = 'Code selected. Use your keyboard to copy it.';
  }
});
