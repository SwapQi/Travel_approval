/* 项目管理：按项目号/项目名称检索，按首字母排序。 */
(function () {
  const root = document.querySelector("[data-project-admin]");
  if (!root) return;

  const search = root.querySelector("[data-project-search]");
  const sort = root.querySelector("[data-project-sort]");
  const tbody = root.querySelector("[data-project-rows]");
  const empty = root.querySelector("[data-project-empty]");
  const count = root.querySelector("[data-project-count]");
  if (!search || !sort || !tbody || !count) return;

  const rows = Array.from(tbody.querySelectorAll("tr[data-project-no]"));
  const total = rows.length;
  const byNo = (a, b) =>
    a.dataset.projectNo.localeCompare(b.dataset.projectNo, "zh-Hans-CN", { sensitivity: "base" });
  const byName = (a, b) =>
    a.dataset.projectName.localeCompare(b.dataset.projectName, "zh-Hans-CN", {
      sensitivity: "base",
    });

  function render() {
    const keyword = search.value.trim().toLowerCase();
    const sorted = rows.slice().sort(sort.value === "name" ? byName : byNo);

    let shown = 0;
    sorted.forEach((row) => {
      const matched =
        !keyword ||
        row.dataset.projectNo.toLowerCase().includes(keyword) ||
        row.dataset.projectName.toLowerCase().includes(keyword);
      row.hidden = !matched;
      if (matched) shown += 1;
      tbody.appendChild(row);
    });

    if (total === 0) {
      count.textContent = "共 0 个项目。";
    } else if (keyword) {
      count.textContent = `筛选出 ${shown} / ${total} 个项目。`;
    } else {
      count.textContent = `共 ${total} 个项目。`;
    }
    if (empty) empty.hidden = !(keyword && shown === 0);
  }

  search.addEventListener("input", render);
  sort.addEventListener("change", render);
  render();
})();
