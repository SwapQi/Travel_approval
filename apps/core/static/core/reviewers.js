(() => {
  const page = document.querySelector("[data-reviewer-search-url]");
  if (!page) return;
  const searchUrl = page.dataset.reviewerSearchUrl || "";

  function hideMenu(menu) {
    menu.hidden = true;
    menu.innerHTML = "";
  }

  function placeMenu(menu, anchor, maxHeight = 240) {
    // 候选层改为 fixed 定位，避免被卡片或滚动容器裁剪，始终显示在页面最上层。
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
      empty.className = "t-reviewer-menu-empty";
      empty.textContent = query ? `未找到匹配「${query}」的人员` : "暂无可选人员";
      menu.append(empty);
    }
    for (const result of results) {
      const item = document.createElement("button");
      item.type = "button";
      item.className = "t-reviewer-option";
      item.dataset.pk = result.pk;
      const name = document.createElement("strong");
      name.textContent = result.name;
      const meta = document.createElement("small");
      meta.textContent = `${result.code} · ${result.department} · ${result.position}`;
      item.append(name, meta);
      menu.append(item);
    }
    placeMenu(menu, anchor);
  }

  async function search(input, menu) {
    const query = input.value.trim();
    try {
      const response = await fetch(`${searchUrl}?q=${encodeURIComponent(query)}`, {
        headers: { Accept: "application/json" },
      });
      if (!response.ok) throw new Error("search failed");
      const data = await response.json();
      renderMenu(menu, data.results || [], query, input);
    } catch {
      menu.innerHTML = "";
      const empty = document.createElement("div");
      empty.className = "t-reviewer-menu-empty";
      empty.textContent = "搜索失败，请稍后重试";
      menu.append(empty);
      placeMenu(menu, input);
    }
  }

  function setupPicker(picker) {
    const input = picker.querySelector("[data-reviewer-search]");
    const menu = picker.querySelector("[data-reviewer-menu]");
    const form = picker.querySelector("[data-reviewer-form]");
    const userField = form ? form.querySelector('input[name="user"]') : null;
    if (!input || !menu || !form || !userField) return;

    let timer = null;
    input.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(() => search(input, menu), 200);
    });
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        const first = menu.querySelector("[data-pk]");
        if (first) first.click();
      } else if (event.key === "Escape") {
        hideMenu(menu);
      }
    });
    input.addEventListener("focus", () => search(input, menu));
    // 按住焦点后再点击候选项，避免 blur 先收起菜单。
    menu.addEventListener("mousedown", (event) => event.preventDefault());
    menu.addEventListener("click", (event) => {
      const item = event.target.closest("[data-pk]");
      if (!item) return;
      userField.value = item.dataset.pk;
      hideMenu(menu);
      form.submit();
    });
  }

  document.querySelectorAll("[data-reviewer-picker]").forEach(setupPicker);

  // 点击卡片外区域收起所有候选层。
  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-reviewer-picker]")) return;
    document.querySelectorAll("[data-reviewer-menu]").forEach((menu) => {
      if (!menu.hidden) hideMenu(menu);
    });
  });
})();
