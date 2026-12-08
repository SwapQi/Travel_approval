// 财务分析图表：浅色主题、单系列柱状图 / 横柱 / 矩形树图，与同数据表格共用一套数据（json_script 注入）。
(() => {
  "use strict";

  // 色板按前端规范 §8 顺序使用：四张图各取一色，同一指标跨页面颜色一致。
  const PALETTE = ["#3b82f6", "#10b981", "#f59e0b", "#8b5cf6"];
  const CHARTS = [
    { node: "chart-traveler-dept", data: "chart-data-traveler-dept", type: "bar", color: 0 },
    { node: "chart-dept-share", data: "chart-data-dept-share", type: "treemap", color: 1 },
    { node: "chart-project-top", data: "chart-data-project-top", type: "barh", color: 2 },
    { node: "chart-travel-type", data: "chart-data-travel-type", type: "bar", color: 3 },
  ];

  const thousands = (value) => Number(value).toLocaleString("zh-CN");

  const readData = (id) => {
    const node = document.getElementById(id);
    if (!node) return null;
    try {
      return JSON.parse(node.textContent);
    } catch {
      return null;
    }
  };

  const baseOption = (data, color) => ({
    backgroundColor: "transparent",
    textStyle: { color: "#666" },
    grid: { containLabel: true, left: 8, right: 24, top: 28, bottom: 8 },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      backgroundColor: "#ffffff",
      borderColor: "#e8e8e8",
      textStyle: { color: "#333" },
      valueFormatter: (value) => `${thousands(value)} ${data.unit}`,
    },
    xAxis: {
      type: "category",
      data: data.categories,
      axisLine: { lineStyle: { color: "#e8e8e8" } },
      axisTick: { show: false },
      axisLabel: { color: "#666" },
    },
    yAxis: {
      type: "value",
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: "#666", formatter: (value) => thousands(value) },
      splitLine: { lineStyle: { color: "#f0f2f5" } },
    },
    series: [
      {
        type: "bar",
        data: data.values,
        barMaxWidth: 36,
        itemStyle: { borderRadius: [4, 4, 0, 0], color },
        label: { show: true, position: "top", color: "#666", formatter: (item) => thousands(item.value) },
      },
    ],
  });

  // 横向柱状图：类别在 Y 轴且倒序（首项在最上方），数值标签放条形右侧。
  const barhOption = (data, color) => ({
    backgroundColor: "transparent",
    textStyle: { color: "#666" },
    grid: { containLabel: true, left: 8, right: 72, top: 8, bottom: 8 },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      backgroundColor: "#ffffff",
      borderColor: "#e8e8e8",
      textStyle: { color: "#333" },
      valueFormatter: (value) => `${thousands(value)} ${data.unit}`,
    },
    xAxis: {
      type: "value",
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: "#666", formatter: (value) => thousands(value) },
      splitLine: { lineStyle: { color: "#f0f2f5" } },
    },
    yAxis: {
      type: "category",
      inverse: true,
      data: data.categories,
      axisLine: { lineStyle: { color: "#e8e8e8" } },
      axisTick: { show: false },
      axisLabel: { color: "#666", width: 150, overflow: "truncate" },
    },
    series: [
      {
        type: "bar",
        data: data.values,
        barMaxWidth: 20,
        itemStyle: { borderRadius: [0, 4, 4, 0], color },
        label: {
          show: true,
          position: "right",
          color: "#666",
          formatter: (item) => thousands(item.value),
        },
      },
    ],
  });

  // 矩形树图：只绘制三级部门色块，不再单独展示二级部门的矩形块/标题条；
  // 同一二级部门下的三级部门聚在一起，且沿用该部门的色系（均为浅色系），
  // 部门内部再靠由深到浅的明暗阶梯区分，色块之间缝隙尽量小、每个色块都带圆角。
  const DEPT_PALETTES = [
    ["#77b3f9", "#85bbfa", "#93c3fb", "#a2cbfc", "#b0d3fd", "#bfdbfe"], // 蓝色系：维保技术中心
    ["#fbbf24", "#fcc447", "#fdcb63", "#fdd480", "#fede9c", "#fde8bf"], // 橘黄色系：项目管理部
    ["#4ade80", "#68e29a", "#83e8b0", "#9eeec7", "#bdf4da", "#d9f9ea"], // 绿色系：经营管理部
    ["#a78bfa", "#b6a0fb", "#c5b5fc", "#d4cafd", "#e2dbfe", "#f0ebfe"], // 紫色系：工艺质量部
  ];
  const DEPT_THEME = {
    维保技术中心: 0,
    项目管理部: 1,
    经营管理部: 2,
    工艺质量部: 3,
  };

  const shadeFor = (palette, index, count) => {
    if (count <= 1) return palette[3];
    const ratio = index / (count - 1);
    return palette[Math.round(ratio * (palette.length - 1))];
  };

  const decorateNodes = (nodes) =>
    nodes.map((node, regionIndex) => {
      const children = Array.isArray(node.children) ? node.children : [];
      const palette =
        DEPT_PALETTES[DEPT_THEME[node.name] ?? regionIndex % DEPT_PALETTES.length];
      return {
        ...node,
        children: children.map((child, index) => ({
          ...child,
          itemStyle: {
            color: shadeFor(palette, index, children.length),
            borderColor: "#ffffff",
            borderWidth: 1,
            gapWidth: 1,
            borderRadius: 6,
          },
        })),
      };
    });

  const treemapOption = (data) => ({
    backgroundColor: "transparent",
    textStyle: { color: "#666" },
    tooltip: {
      trigger: "item",
      backgroundColor: "#ffffff",
      borderColor: "#e8e8e8",
      textStyle: { color: "#333" },
      formatter: (item) => {
        const share = item.data.share ? `（${item.data.share}）` : "";
        return `${item.name}<br/>EAS 差旅金额：${thousands(item.value)} ${data.unit}${share}`;
      },
    },
    series: [
      {
        type: "treemap",
        roam: false,
        nodeClick: false,
        breadcrumb: { show: false },
        top: 0,
        left: 0,
        right: 0,
        bottom: 0,
        levels: [
          { itemStyle: { borderColor: "transparent", borderWidth: 0, gapWidth: 0 } },
          {
            // 二级部门仅用于分组布局，不渲染独立色块与标题。
            itemStyle: { borderColor: "transparent", borderWidth: 0, gapWidth: 2 },
            upperLabel: { show: false },
            label: { show: false },
          },
          {
            itemStyle: { borderColor: "#ffffff", borderWidth: 1, gapWidth: 1, borderRadius: 6 },
            label: {
              show: true,
              color: "#334155",
              fontSize: 12,
              formatter: (item) => (item.data.share ? `${item.name}\n${item.data.share}` : item.name),
            },
          },
        ],
        data: decorateNodes(data.nodes),
      },
    ],
  });

  const hasData = (chart, data) =>
    chart.type === "treemap"
      ? Array.isArray(data.nodes) && data.nodes.length > 0
      : Array.isArray(data.categories) && data.categories.length > 0;

  const buildOption = (chart, data) => {
    const color = PALETTE[chart.color % PALETTE.length];
    if (chart.type === "treemap") return treemapOption(data);
    if (chart.type === "barh") return barhOption(data, color);
    return baseOption(data, color);
  };

  // 图表按面板首次显示时才初始化：隐藏面板宽度为 0，提前 init 会得到空白图。
  const render = (chart) => {
    const node = document.getElementById(chart.node);
    const data = readData(chart.data);
    if (!node || !data || !hasData(chart, data)) return;
    const instance = window.echarts.getInstanceByDom(node) || window.echarts.init(node);
    instance.setOption(buildOption(chart, data));
    instance.resize();
  };

  const isVisible = (node) => {
    const panel = node.closest("[data-switch-panel]");
    if (!panel) return true;
    return panel.classList.contains("is-active") && !panel.hasAttribute("hidden");
  };

  // 出差报告统计：右侧栏四个部门圆环进度条——浅灰底环表示 100% 轨道，
  // 蓝紫圆角进度弧表示完成率，圆心仅显示百分比。
  const REPORT_DATA = "chart-data-report-progress";
  const REPORT_TRACK_COLOR = "#e5e7eb";
  const REPORT_PROGRESS_COLOR = "#6366f1";

  const reportPieOption = (dept) => {
    const hasData = dept.total > 0;
    const rate = hasData ? dept.rate : 0;
    return {
      backgroundColor: "transparent",
      tooltip: {
        trigger: "item",
        backgroundColor: "#ffffff",
        borderColor: "#e8e8e8",
        textStyle: { color: "#333" },
        formatter: () =>
          `${dept.label} · 完成率 ${rate}%（${dept.signed} / ${dept.total} 份）`,
      },
      series: [
        {
          type: "gauge",
          startAngle: 90,
          endAngle: -270,
          radius: "88%",
          pointer: { show: false },
          anchor: { show: false },
          progress: {
            show: true,
            width: 20,
            roundCap: true,
            itemStyle: { color: REPORT_PROGRESS_COLOR },
          },
          axisLine: {
            lineStyle: { width: 20, color: [[1, REPORT_TRACK_COLOR]] },
          },
          axisTick: { show: false },
          splitLine: { show: false },
          axisLabel: { show: false },
          title: { show: false },
          detail: {
            offsetCenter: [0, 0],
            formatter: () => (hasData ? `${dept.rate}%` : "—"),
            fontSize: 15,
            fontWeight: 700,
            color: "#1f2937",
          },
          data: [{ value: rate }],
        },
      ],
    };
  };

  const renderReportPies = () => {
    const data = readData(REPORT_DATA);
    if (!Array.isArray(data)) return;
    data.forEach((dept, index) => {
      const node = document.getElementById(`chart-report-${index}`);
      if (!node) return;
      const instance = window.echarts.getInstanceByDom(node) || window.echarts.init(node);
      instance.setOption(reportPieOption(dept));
      instance.resize();
    });
  };

  const renderVisible = () => {
    CHARTS.forEach((chart) => {
      const node = document.getElementById(chart.node);
      if (node && isVisible(node)) render(chart);
    });
  };

  const init = () => {
    if (typeof window.echarts === "undefined") return;
    renderVisible();
    renderReportPies();
    // 通用切换脚本在面板显示后派发该事件，用于补建图表。
    document.addEventListener("t:panel-shown", renderVisible);
    window.addEventListener("resize", () => {
      CHARTS.forEach((chart) => {
        const node = document.getElementById(chart.node);
        const instance = node ? window.echarts.getInstanceByDom(node) : null;
        if (instance) instance.resize();
      });
      renderReportPies();
    });
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
