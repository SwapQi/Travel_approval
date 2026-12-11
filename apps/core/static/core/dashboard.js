// 事业部总览趋势图：读取 json_script 注入的近 N 个月预估费用，用 ECharts 画折线。
(() => {
  "use strict";

  const readData = (id) => {
    const node = document.getElementById(id);
    if (!node) return null;
    try {
      return JSON.parse(node.textContent);
    } catch {
      return null;
    }
  };

  const trendOption = (data) => ({
    backgroundColor: "transparent",
    textStyle: { color: "#52647d" },
    grid: { containLabel: true, left: 8, right: 24, top: 28, bottom: 8 },
    tooltip: {
      trigger: "axis",
      backgroundColor: "#ffffff",
      borderColor: "#dce4ef",
      textStyle: { color: "#172b4d" },
      valueFormatter: (value) => `${Number(value).toLocaleString("zh-CN")} ${data.unit}`,
    },
    xAxis: {
      type: "category",
      boundaryGap: false,
      data: data.labels,
      axisLine: { lineStyle: { color: "#dce4ef" } },
      axisTick: { show: false },
      axisLabel: { color: "#52647d" },
    },
    yAxis: {
      type: "value",
      name: data.unit,
      nameTextStyle: { color: "#8a99ad" },
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: "#52647d" },
      splitLine: { lineStyle: { color: "#eef2f8" } },
    },
    series: [
      {
        type: "line",
        data: data.values,
        smooth: true,
        symbolSize: 6,
        itemStyle: { color: "#2563eb" },
        lineStyle: { width: 2, color: "#2563eb" },
        areaStyle: { color: "rgba(37, 99, 235, 0.12)" },
        label: {
          show: true,
          position: "top",
          color: "#52647d",
          formatter: (item) => Number(item.value).toLocaleString("zh-CN"),
        },
      },
    ],
  });

  // 趋势图在面板可见时才初始化：隐藏面板宽度为 0，提前 init 会得到空白图。
  const isVisible = (node) => {
    const panel = node.closest("[data-switch-panel]");
    if (!panel) return true;
    return panel.classList.contains("is-active") && !panel.hasAttribute("hidden");
  };

  const init = () => {
    if (typeof window.echarts === "undefined") return;
    const instances = [];

    const render = (node) => {
      if (!isVisible(node)) return;
      const data = readData(node.dataset.trendChart);
      if (!data || !Array.isArray(data.labels) || data.labels.length === 0) return;
      const instance = window.echarts.getInstanceByDom(node) || window.echarts.init(node);
      instance.setOption(trendOption(data));
      instance.resize();
      if (!instances.includes(instance)) instances.push(instance);
    };

    const renderVisible = () => {
      document.querySelectorAll("[data-trend-chart]").forEach(render);
    };

    renderVisible();
    // 通用切换脚本在面板显示后派发该事件，用于补建图表。
    document.addEventListener("t:panel-shown", renderVisible);
    window.addEventListener("resize", () => instances.forEach((instance) => instance.resize()));
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();

// 费用池动画水池：点击部门分段按钮，切换水位与明细（数据来自 overview-pool-data）。
(() => {
  "use strict";

  const root = document.getElementById("overview-pool-data");
  if (!root) return;
  let series;
  try {
    series = JSON.parse(root.textContent);
  } catch {
    return;
  }
  if (!Array.isArray(series) || series.length === 0) return;

  const tank = document.getElementById("overview-pool-tank");
  const fill = document.getElementById("overview-pool-fill");
  const percentNode = document.getElementById("overview-pool-percent");
  const statusNode = document.getElementById("overview-pool-status");
  const eyebrow = document.getElementById("overview-pool-eyebrow");
  const available = document.getElementById("overview-pool-available");
  const availableSecond = document.getElementById("overview-pool-available-2");
  const spent = document.getElementById("overview-pool-spent");
  const reserved = document.getElementById("overview-pool-reserved");
  const barSpent = document.getElementById("overview-pool-bar-spent");
  const barReserved = document.getElementById("overview-pool-bar-reserved");
  const note = document.getElementById("overview-pool-note");
  const tabs = Array.from(document.querySelectorAll("[data-pool-tab]"));

  const money = (value) => `¥${value}`;
  const barWidth = (part, total) => {
    const whole = Number(total);
    if (!whole || whole <= 0) return 0;
    return Math.min(100, Math.max(0, (Number(part) / whole) * 100));
  };
  const setBadge = (node, text, tone) => {
    if (!node) return;
    node.textContent = text;
    node.classList.remove(
      "t-badge-ok",
      "t-badge-warn",
      "t-badge-danger",
      "t-badge-neutral",
      "t-badge-info",
    );
    node.classList.add(tone);
  };

  const render = (item) => {
    if (!item) return;
    const level = Number(item.level) || 0;
    const negative = item.alert === "negative";
    const warning = item.alert === "threshold";
    const low = level < 45;
    if (tank) {
      tank.classList.toggle("is-negative", negative);
      tank.classList.toggle("is-warning", warning);
      tank.classList.toggle("is-low", low && !negative && !warning);
      tank.setAttribute("aria-label", `${item.name} 当前可用水位 ${item.percent}%`);
    }
    if (fill) fill.style.height = `${level}%`;
    if (percentNode) percentNode.innerHTML = `${item.percent}<span>%</span>`;
    if (eyebrow) eyebrow.textContent = `${item.name}可用额度`;
    if (negative) setBadge(statusNode, "负余额预警", "t-badge-danger");
    else if (warning) setBadge(statusNode, "水位预警", "t-badge-warn");
    else setBadge(statusNode, "运行平稳", "t-badge-ok");
    if (available) {
      available.textContent = money(item.available);
      available.classList.toggle("t-pool-negative", negative);
    }
    if (availableSecond) availableSecond.textContent = money(item.available);
    if (spent) spent.textContent = money(item.spent);
    if (reserved) reserved.textContent = money(item.reserved);
    if (barSpent) barSpent.style.width = `${barWidth(item.spent, item.total)}%`;
    if (barReserved) barReserved.style.width = `${barWidth(item.reserved, item.total)}%`;
    if (note) {
      const line = item.threshold_amount ? ` · 预警线 ${money(item.threshold_amount)}` : "";
      note.textContent = `总预算 ${money(item.total)}${line}`;
    }
  };

  const select = (index, focus) => {
    tabs.forEach((tab, i) => {
      const active = i === index;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", active ? "true" : "false");
      if (active && focus) tab.focus();
    });
    render(series[index]);
  };

  tabs.forEach((tab) => {
    tab.addEventListener("click", () => select(Number(tab.dataset.poolTab)));
    tab.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
      event.preventDefault();
      const index = Number(tab.dataset.poolTab);
      const next =
        event.key === "ArrowRight"
          ? (index + 1) % tabs.length
          : (index - 1 + tabs.length) % tabs.length;
      select(next, true);
    });
  });
})();
