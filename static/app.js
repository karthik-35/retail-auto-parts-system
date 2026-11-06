document.addEventListener('submit', (event) => {
  const form = event.target;
  if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) {
    event.preventDefault();
    return;
  }
  if (form.hasAttribute('data-single-submit')) {
    if (form.dataset.submitting) {
      event.preventDefault();
      return;
    }
    form.dataset.submitting = 'true';
    form.querySelectorAll('button[type="submit"]').forEach((button) => {
      button.disabled = true;
      button.textContent = 'Placing your order…';
    });
  }
});
// Back/forward cache can restore the old DOM without making an HTTP request.
window.addEventListener('pageshow', (event) => {
  if (event.persisted) window.location.reload();
});

// Only selected purchase-order lines need quantities and supplier costs.
document.querySelectorAll('[data-purchase-line]').forEach((row) => {
  const checkbox = row.querySelector('input[type="checkbox"]');
  const updateFields = () => {
    row.querySelectorAll('input[type="number"]').forEach((field) => {
      field.disabled = !checkbox.checked;
      field.required = checkbox.checked;
    });
  };
  checkbox.addEventListener('change', updateFields);
  updateFields();
});
