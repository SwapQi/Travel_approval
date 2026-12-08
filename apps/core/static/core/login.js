(() => {
  document.querySelectorAll("[data-password-toggle]").forEach((button) => {
    const input = document.getElementById(button.dataset.passwordToggle);
    if (!input) return;

    button.addEventListener("click", () => {
      const revealed = input.type === "password";
      input.type = revealed ? "text" : "password";
      button.textContent = revealed ? "隐藏" : "显示";
      button.setAttribute("aria-pressed", String(revealed));
      button.setAttribute("aria-label", revealed ? "隐藏密码" : "显示密码");
      input.focus();
    });
  });

  // 前景框关闭：有可返回的上一页就退出，否则保留页面并提示登录入口仍在。
  const closeButton = document.querySelector("[data-login-close]");
  if (closeButton) {
    closeButton.addEventListener("click", () => {
      if (window.history.length > 1) {
        window.history.back();
        return;
      }
      window.location.reload();
    });
  }
})();
