(() => {
  document.querySelectorAll("[data-password-toggle]").forEach((button) => {
    const input = document.getElementById(button.dataset.passwordToggle);
    if (!input) return;

    button.addEventListener("click", () => {
      const revealed = input.type === "password";
      input.type = revealed ? "text" : "password";
      button.setAttribute("aria-pressed", String(revealed));
      button.setAttribute("aria-label", revealed ? "隐藏密码" : "显示密码");
      input.focus();
    });
  });
})();
