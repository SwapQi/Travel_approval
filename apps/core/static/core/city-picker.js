// 城市搜索选择：出差城市与财务「主要出差城市」共用的候选层。
// 数据来自 core:city-search；下拉框仅渲染已选项，其余候选按需搜索。
(() => {
  function searchUrl(picker) {
    const form = picker.closest("form");
    return (form && form.dataset.citySearchUrl) || "";
  }

  function hideMenu(menu) {
    menu.hidden = true;
    menu.innerHTML = "";
  }

  function placeMenu(menu, anchor, maxHeight = 240) {
    // 候选层 fixed 定位，避免被表格滚动容器裁剪。
    const rect = anchor.getBoundingClientRect();
    const gap = 4;
    menu.style.left = `${rect.left}px`;
    menu.style.width = `${rect.width}px`;
    menu.hidden = false;
    const menuHeight = Math.min(menu.scrollHeight, maxHeight);
    const spaceBelow = window.innerHeight - rect.bottom - gap - 8;
    const openUp = spaceBelow < menuHeight && rect.top > spaceBelow;
    menu.style.top = openUp
      ? `${Math.max(8, rect.top - menuHeight - gap)}px`
      : `${rect.bottom + gap}px`;
  }

  function renderMenu(menu, results, query, anchor) {
    menu.innerHTML = "";
    if (!results.length) {
      const empty = document.createElement("div");
      empty.className = "t-city-empty";
      empty.textContent = query ? `未找到匹配「${query}」的城市` : "暂无可选城市";
      menu.append(empty);
    }
    for (const result of results) {
      const item = document.createElement("button");
      item.type = "button";
      item.className = "t-city-option";
      item.dataset.cityPk = result.pk;
      item.dataset.cityName = result.name;
      const name = document.createElement("strong");
      name.textContent = result.name;
      const meta = document.createElement("small");
      meta.textContent = result.is_major ? `${result.pinyin} · 主要城市` : result.pinyin;
      item.append(name, meta);
      menu.append(item);
    }
    placeMenu(menu, anchor);
  }

  async function fetchCities(query, menu, anchor) {
    const url = searchUrl(anchor.closest("[data-city-picker]"));
    if (!url) return;
    try {
      const response = await fetch(`${url}?q=${encodeURIComponent(query.trim())}`, {
        headers: { Accept: "application/json" },
      });
      if (!response.ok) throw new Error("search failed");
      const data = await response.json();
      renderMenu(menu, data.results || [], query, anchor);
    } catch {
      menu.innerHTML = "";
      const empty = document.createElement("div");
      empty.className = "t-city-empty";
      empty.textContent = "搜索失败，请稍后重试";
      menu.append(empty);
      placeMenu(menu, anchor);
    }
  }

  function setupPicker(picker) {
    if (picker.dataset.cityPickerReady) return;
    const select = picker.querySelector("select");
    const search = picker.querySelector("[data-city-search]");
    const menu = picker.querySelector("[data-city-menu]");
    if (!select || !search || !menu) return;
    picker.dataset.cityPickerReady = "true";
    // 增强模式：隐藏原生下拉，展示搜索输入；无 JS 时原生下拉仍可用。
    select.hidden = true;
    search.hidden = false;
    const selected = select.selectedOptions[0];
    if (selected && selected.value) search.value = selected.textContent.trim();

    let timer = null;
    search.addEventListener("input", () => {
      // 手动改动搜索词即视为重新选择，先撤销原选择，避免提交与可见内容不一致。
      const option = select.selectedOptions[0];
      if (option && option.value && search.value.trim() !== option.textContent.trim()) {
        select.value = "";
        select.dispatchEvent(new Event("change", { bubbles: true }));
      }
      clearTimeout(timer);
      timer = setTimeout(() => fetchCities(search.value, menu, search), 200);
    });
    search.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        const first = menu.querySelector("[data-city-pk]");
        if (first) first.click();
      } else if (event.key === "Escape") {
        hideMenu(menu);
      }
    });
    search.addEventListener("focus", () => {
      fetchCities(select.value ? "" : search.value, menu, search);
    });
    // 按住焦点后再点击候选项，避免 blur 先收起菜单。
    menu.addEventListener("mousedown", (event) => event.preventDefault());
    menu.addEventListener("click", (event) => {
      const item = event.target.closest("[data-city-pk]");
      if (!item) return;
      // 原生下拉被裁剪为仅已选项，先把候选项补进 options，否则赋值无效。
      let option = [...select.options].find((candidate) => candidate.value === item.dataset.cityPk);
      if (!option) {
        option = new Option(item.dataset.cityName, item.dataset.cityPk);
        select.add(option);
      }
      select.value = item.dataset.cityPk;
      search.value = item.dataset.cityName;
      hideMenu(menu);
      // 通知页面（如交通费试算）城市已变更。
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
  }

  function setupAll(root) {
    (root || document).querySelectorAll("[data-city-picker]").forEach(setupPicker);
  }

  document.addEventListener("click", (event) => {
    document.querySelectorAll("[data-city-menu]:not([hidden])").forEach((menu) => {
      if (!menu.closest("[data-city-picker]").contains(event.target)) hideMenu(menu);
    });
  });

  function closeMenusOnViewportChange(event) {
    if (event.target instanceof Element && event.target.closest("[data-city-menu]")) return;
    document.querySelectorAll("[data-city-menu]:not([hidden])").forEach(hideMenu);
  }
  window.addEventListener("scroll", closeMenusOnViewportChange, true);
  window.addEventListener("resize", closeMenusOnViewportChange);

  window.CityPicker = { setupAll };
  setupAll();
})();
