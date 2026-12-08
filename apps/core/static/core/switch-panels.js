// 卡片内通用分段切换：data-switch-tab 按钮与 data-switch-panel 面板一一对应。
(() => {
  "use strict";

  // 面板从 display:none 恢复显示后，ECharts 容器宽度可能为 0，需要重新计算尺寸。
  const resizeCharts = (root) => {
    if (typeof window.echarts === "undefined") return;
    root.querySelectorAll("[data-trend-chart], .t-monthly-chart").forEach((node) => {
      const instance = window.echarts.getInstanceByDom(node);
      if (instance) instance.resize();
    });
  };

  document.querySelectorAll(".t-switch-card").forEach((card) => {
    const tabs = Array.from(card.querySelectorAll("[data-switch-tab]"));
    const panels = Array.from(card.querySelectorAll("[data-switch-panel]"));
    if (!tabs.length || !panels.length) return;

    const activate = (key, focus) => {
      tabs.forEach((tab) => {
        const active = tab.dataset.switchTab === key;
        tab.classList.toggle("is-active", active);
        tab.setAttribute("aria-selected", active ? "true" : "false");
        if (active && focus) tab.focus();
      });
      panels.forEach((panel) => {
        const active = panel.dataset.switchPanel === key;
        panel.classList.toggle("is-active", active);
        if (active) panel.removeAttribute("hidden");
        else panel.setAttribute("hidden", "");
        if (!active) return;
        // 面板刚显示时图表尺寸可能仍为 0，下一帧再 resize；未初始化的图表由页面脚本监听事件后补建。
        window.requestAnimationFrame(() => {
          resizeCharts(panel);
          panel.dispatchEvent(new CustomEvent("t:panel-shown", { detail: { panel }, bubbles: true }));
        });
      });
    };

    tabs.forEach((tab, index) => {
      tab.addEventListener("click", () => activate(tab.dataset.switchTab));
      tab.addEventListener("keydown", (event) => {
        if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
        event.preventDefault();
        const next =
          event.key === "ArrowRight"
            ? (index + 1) % tabs.length
            : (index - 1 + tabs.length) % tabs.length;
        activate(tabs[next].dataset.switchTab, true);
      });
    });
  });
})();
