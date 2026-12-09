document.addEventListener("wheel", (event) => {
  const input = event.target;
  if (!(input instanceof HTMLInputElement) || input !== document.activeElement ||
      input.type !== "number" || input.step === "any" ||
      input.matches(":disabled") || input.readOnly || !event.cancelable ||
      event.ctrlKey || event.metaKey || event.shiftKey || !event.deltaY ||
      Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;

  event.preventDefault();
  const previous = input.value;
  if (previous === "" && event.deltaY > 0 && input.min !== "" && Number(input.min) >= 0) return;

  try {
    if (event.deltaY < 0) input.stepUp();
    else input.stepDown();
  } catch {
    return;
  }

  if (input.value !== previous) {
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }
}, { passive: false });
