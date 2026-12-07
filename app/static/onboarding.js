// Copy the welcome request, then let the original OAuth client finish connecting.
const onboardingButton = document.querySelector("#copy-onboarding");
onboardingButton?.addEventListener("click", async () => {
  const prompt = onboardingButton.dataset.onboarding;
  const label = onboardingButton.querySelector(".label");
  onboardingButton.disabled = true;
  let copied = false;
  try {
    await navigator.clipboard.writeText(prompt);
    copied = true;
  } catch {
    const field = document.createElement("textarea");
    field.className = "onboarding-copy-buffer";
    field.value = prompt;
    field.setAttribute("readonly", "");
    document.body.append(field);
    field.select();
    try { copied = document.execCommand("copy"); } catch { copied = false; }
    field.remove();
  }
  if (!copied) {
    // Keep the connection code on this page until the person has the prompt.
    const manual = window.prompt("Copy this onboarding prompt, then choose OK to continue:", prompt);
    if (manual !== prompt) {
      onboardingButton.disabled = false;
      return;
    }
  }
  label.textContent = "Copied";
  onboardingButton.classList.add("copied");
  if (onboardingButton.dataset.callback) {
    window.location.assign(onboardingButton.dataset.callback);
  } else {
    onboardingButton.disabled = false;
  }
});
