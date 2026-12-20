/* Column sorting, filtering and pagination for every data table. */
(function () {
  "use strict";

  var params = new URLSearchParams(window.location.search);
  var tables = Array.prototype.slice.call(
    document.querySelectorAll("table[data-table-tools]"));

  function normalized(value) {
    return String(value || "").replace(/\s+/g, " ").trim().toLocaleLowerCase("ru");
  }

  function cellText(row, index) {
    var cell = row.cells[index];
    return cell ? (cell.getAttribute("data-sort") || cell.innerText || cell.textContent || "")
      .replace(/\s+/g, " ").trim() : "";
  }

  function dateValue(value) {
    var text = String(value || "").trim();
    var match = text.match(/^(\d{1,2})\.(\d{1,2})\.(\d{4})(?:\s+(\d{1,2}):(\d{2}))?$/);
    if (match) {
      return Date.UTC(
        Number(match[3]), Number(match[2]) - 1, Number(match[1]),
        Number(match[4] || 0), Number(match[5] || 0));
    }
    if (/^\d{4}-\d{2}-\d{2}/.test(text)) {
      var parsed = Date.parse(text);
      return Number.isNaN(parsed) ? null : parsed;
    }
    return null;
  }

  function compareValues(left, right) {
    var leftDate = dateValue(left);
    var rightDate = dateValue(right);
    if (leftDate !== null && rightDate !== null) return leftDate - rightDate;

    var leftText = String(left || "").trim().replace(",", ".");
    var rightText = String(right || "").trim().replace(",", ".");
    var numeric = /^-?\d+(?:\.\d+)?$/;
    if (numeric.test(leftText) && numeric.test(rightText)) {
      return Number(leftText) - Number(rightText);
    }
    return String(left || "").localeCompare(
      String(right || ""), "ru", {numeric: true, sensitivity: "base"});
  }

  function queryKey(id, suffix) {
    return "tt_" + id + "_" + suffix;
  }

  var activePopover = null;
  var activeTrigger = null;

  function positionPopover(panel, trigger) {
    if (!panel || panel.hidden || !trigger) return;
    var anchor = trigger.getBoundingClientRect();
    var bounds = panel.getBoundingClientRect();
    var left = Math.max(8, Math.min(
      anchor.left, window.innerWidth - bounds.width - 8));
    var below = anchor.bottom + bounds.height + 8 <= window.innerHeight;
    var top = below ? anchor.bottom + 4 : anchor.top - bounds.height - 4;
    panel.style.left = left + "px";
    panel.style.top = Math.max(8, top) + "px";
  }

  function closePopover(restoreFocus) {
    if (!activePopover) return;
    activePopover.hidden = true;
    if (activeTrigger) {
      activeTrigger.setAttribute("aria-expanded", "false");
      if (restoreFocus) activeTrigger.focus({preventScroll: true});
    }
    activePopover = null;
    activeTrigger = null;
  }

  function openPopover(panel, trigger) {
    if (activePopover === panel) {
      closePopover(false);
      return;
    }
    closePopover(false);
    panel.hidden = false;
    activePopover = panel;
    activeTrigger = trigger;
    trigger.setAttribute("aria-expanded", "true");
    positionPopover(panel, trigger);
    var firstControl = panel.querySelector('input[type="search"], select, button');
    if (firstControl) firstControl.focus({preventScroll: true});
  }

  document.addEventListener("click", function (event) {
    if (!activePopover) return;
    if (activePopover.contains(event.target)
        || (activeTrigger && activeTrigger.contains(event.target))) return;
    closePopover(false);
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && activePopover) closePopover(true);
  });
  window.addEventListener("resize", function () {
    positionPopover(activePopover, activeTrigger);
  });
  window.addEventListener("scroll", function () {
    positionPopover(activePopover, activeTrigger);
  }, true);

  function enhance(table, tableIndex) {
    var head = table.tHead;
    var body = table.tBodies[0];
    if (!head || !head.rows.length || !body) return;

    var id = table.getAttribute("data-table-tools") || ("table-" + tableIndex);
    var originalRows = Array.prototype.slice.call(body.rows).map(function (row, index) {
      return {row: row, index: index};
    });
    var headers = Array.prototype.slice.call(head.rows[head.rows.length - 1].cells);
    var cardMode = headers.length > 5;
    var filters = {};
    var sortIndex = null;
    var sortDirection = "asc";
    var pageSize = Number(params.get(queryKey(id, "size"))) || 25;
    var page = Math.max(1, Number(params.get(queryKey(id, "page"))) || 1);
    var filterControls = [];
    var sortTriggers = [];
    var columnLabels = [];
    var columnTitles = [];
    var triggerHeaders = [];

    function setParam(suffix, value) {
      var key = queryKey(id, suffix);
      if (value === "" || value === null || value === undefined) params.delete(key);
      else params.set(key, String(value));
      window.history.replaceState(null, "", window.location.pathname
        + (params.toString() ? "?" + params.toString() : "")
        + window.location.hash);
    }

    function apply() {
      var visible = originalRows.filter(function (entry) {
        return Object.keys(filters).every(function (key) {
          var filter = filters[key];
          var value = normalized(cellText(entry.row, Number(key)));
          if (filter.text && value.indexOf(normalized(filter.text)) === -1) return false;
          if (filter.exact && value !== normalized(filter.exact)) return false;
          return true;
        });
      });

      if (sortIndex !== null) {
        visible.sort(function (a, b) {
          var result = compareValues(
            cellText(a.row, sortIndex), cellText(b.row, sortIndex));
          if (result === 0) result = a.index - b.index;
          return sortDirection === "desc" ? -result : result;
        });
      }

      var totalPages = Math.max(1, Math.ceil(visible.length / pageSize));
      page = Math.min(page, totalPages);
      var start = (page - 1) * pageSize;
      var pageRows = visible.slice(start, start + pageSize);
      pageRows.forEach(function (entry) { body.appendChild(entry.row); });
      originalRows.forEach(function (entry) {
        entry.row.hidden = pageRows.indexOf(entry) === -1;
      });
      emptyRow.hidden = visible.length !== 0;
      count.textContent = visible.length
        ? "Показано " + (start + 1) + "–" + Math.min(start + pageSize, visible.length)
          + " из " + visible.length
        : "Нет строк по выбранным условиям";
      previous.disabled = page <= 1;
      next.disabled = page >= totalPages;
      pageLabel.textContent = "Страница " + page + " из " + totalPages;
      setParam("page", page === 1 ? "" : page);
    }

    headers.forEach(function (header, columnIndex) {
      var label = (header.textContent || "").replace(/\s+/g, " ").trim();
      var normalizedLabel = normalized(label);
      columnLabels[columnIndex] = normalizedLabel;
      columnTitles[columnIndex] = /^(действие|действия|выбрать)$/.test(normalizedLabel) ? "" : label;
      if (!label || /^(действие|действия|выбрать)$/.test(normalizedLabel)
          || header.hasAttribute("data-no-table-tools")) return;

      var headerLabel = document.createElement("span");
      headerLabel.className = "table-column-label";
      while (header.firstChild) headerLabel.appendChild(header.firstChild);
      var icon = document.createElement("span");
      icon.className = "table-column-icon";
      icon.setAttribute("aria-hidden", "true");
      icon.textContent = "⌄";
      var trigger = document.createElement("button");
      trigger.type = "button";
      trigger.className = "table-column-trigger";
      trigger.setAttribute("aria-label", "Фильтр и сортировка: " + label);
      trigger.setAttribute("aria-haspopup", "true");
      trigger.setAttribute("aria-expanded", "false");
      var nameLabel = document.createElement("span");
      nameLabel.className = "table-column-name";
      nameLabel.textContent = label;
      trigger.appendChild(nameLabel);
      trigger.appendChild(icon);
      header.appendChild(headerLabel);
      header.appendChild(trigger);

      var panel = document.createElement("div");
      panel.className = "table-column-panel";
      panel.hidden = true;
      panel.id = "table-tools-" + id + "-" + columnIndex;
      panel.setAttribute("role", "dialog");
      panel.setAttribute("aria-label", "Фильтр и сортировка: " + label);
      trigger.setAttribute("aria-controls", panel.id);
      var sortTitle = document.createElement("span");
      sortTitle.className = "table-tools-title";
      sortTitle.textContent = "Сортировка";
      panel.appendChild(sortTitle);

      var ascending = document.createElement("button");
      ascending.type = "button";
      ascending.textContent = "По возрастанию";
      var descending = document.createElement("button");
      descending.type = "button";
      descending.textContent = "По убыванию";
      var clearSort = document.createElement("button");
      clearSort.type = "button";
      clearSort.className = "secondary";
      clearSort.textContent = "Без сортировки";

      ascending.addEventListener("click", function () {
        sortIndex = columnIndex;
        sortDirection = "asc";
        setParam("sort", columnIndex);
        setParam("dir", sortDirection);
        trigger.classList.add("is-sorted");
        icon.textContent = "↑";
        page = 1;
        apply();
      });
      descending.addEventListener("click", function () {
        sortIndex = columnIndex;
        sortDirection = "desc";
        setParam("sort", columnIndex);
        setParam("dir", sortDirection);
        trigger.classList.add("is-sorted");
        icon.textContent = "↓";
        page = 1;
        apply();
      });
      clearSort.addEventListener("click", function () {
        sortIndex = null;
        setParam("sort", "");
        setParam("dir", "");
        sortTriggers.forEach(function (entry) {
          entry.classList.remove("is-sorted");
        });
        sortTriggers.forEach(function (entry) {
          entry.querySelector(".table-column-icon").textContent = "⌄";
        });
        page = 1;
        apply();
      });
      panel.appendChild(ascending);
      panel.appendChild(descending);
      panel.appendChild(clearSort);

      var filterTitle = document.createElement("label");
      filterTitle.className = "table-tools-title";
      filterTitle.textContent = "Фильтр по столбцу";
      panel.appendChild(filterTitle);

      var textFilter = document.createElement("input");
      textFilter.type = "search";
      textFilter.placeholder = "Содержит…";
      textFilter.setAttribute("aria-label", "Фильтр: " + label);
      textFilter.value = params.get(queryKey(id, "filter_" + columnIndex)) || "";
      textFilter.addEventListener("input", function () {
        filters[columnIndex] = filters[columnIndex] || {};
        filters[columnIndex].text = textFilter.value;
        setParam("filter_" + columnIndex, textFilter.value);
        trigger.classList.toggle(
          "has-filter",
          Boolean(textFilter.value || (filters[columnIndex].exact || "")));
        page = 1;
        apply();
      });
      panel.appendChild(textFilter);

      var distinct = [];
      originalRows.forEach(function (entry) {
        var value = cellText(entry.row, columnIndex);
        if (value && distinct.indexOf(value) === -1) distinct.push(value);
      });
      if (distinct.length > 1 && distinct.length <= 30) {
        var exactFilter = document.createElement("select");
        exactFilter.setAttribute("aria-label", "Точное значение: " + label);
        var anyOption = document.createElement("option");
        anyOption.value = "";
        anyOption.textContent = "Любое значение";
        exactFilter.appendChild(anyOption);
        distinct.sort(function (a, b) { return compareValues(a, b); });
        distinct.forEach(function (value) {
          var option = document.createElement("option");
          option.value = value;
          option.textContent = value;
          exactFilter.appendChild(option);
        });
        exactFilter.value = params.get(queryKey(id, "exact_" + columnIndex)) || "";
        exactFilter.addEventListener("change", function () {
          filters[columnIndex] = filters[columnIndex] || {};
          filters[columnIndex].exact = exactFilter.value;
          setParam("exact_" + columnIndex, exactFilter.value);
          trigger.classList.toggle(
            "has-filter",
            Boolean(exactFilter.value || (filters[columnIndex].text || "")));
          page = 1;
          apply();
        });
        panel.appendChild(exactFilter);
        filterControls[columnIndex] = exactFilter;
      }

      var clearFilter = document.createElement("button");
      clearFilter.type = "button";
      clearFilter.className = "secondary";
      clearFilter.textContent = "Очистить фильтр";
      clearFilter.addEventListener("click", function () {
        textFilter.value = "";
        if (filterControls[columnIndex]) filterControls[columnIndex].value = "";
        filters[columnIndex] = {};
        setParam("filter_" + columnIndex, "");
        setParam("exact_" + columnIndex, "");
        trigger.classList.remove("has-filter");
        page = 1;
        apply();
      });
      panel.appendChild(clearFilter);
      filterControls[columnIndex] = filterControls[columnIndex] || null;

      panel.style.left = "8px";
      panel.style.top = "8px";
      document.body.appendChild(panel);
      trigger.addEventListener("click", function () {
        openPopover(panel, trigger);
      });
      sortTriggers[columnIndex] = trigger;
      triggerHeaders[columnIndex] = header;

      var textValue = textFilter.value;
      var exactValue = params.get(queryKey(id, "exact_" + columnIndex)) || "";
      if (textValue || exactValue) {
        filters[columnIndex] = {text: textValue, exact: exactValue};
        trigger.classList.add("has-filter");
      }
    });

    var selectedSort = params.get(queryKey(id, "sort"));
    if (selectedSort !== null && Number.isInteger(Number(selectedSort))
        && Number(selectedSort) >= 0 && Number(selectedSort) < headers.length) {
      sortIndex = Number(selectedSort);
      sortDirection = params.get(queryKey(id, "dir")) === "desc" ? "desc" : "asc";
      if (sortTriggers[sortIndex]) {
        sortTriggers[sortIndex].classList.add("is-sorted");
        sortTriggers[sortIndex].querySelector(".table-column-icon").textContent =
          sortDirection === "desc" ? "↓" : "↑";
      }
    }

    var emptyRow = document.createElement("tr");
    emptyRow.className = "table-tools-empty";
    var emptyCell = document.createElement("td");
    emptyCell.colSpan = Math.max(1, headers.length);
    emptyCell.textContent = "Нет строк по выбранным условиям.";
    emptyRow.appendChild(emptyCell);
    body.appendChild(emptyRow);

    var pager = document.createElement("div");
    pager.className = "table-tools-pager";
    var count = document.createElement("span");
    count.className = "table-tools-count";
    var previous = document.createElement("button");
    previous.type = "button";
    previous.className = "secondary";
    previous.textContent = "← Назад";
    var pageLabel = document.createElement("span");
    var next = document.createElement("button");
    next.type = "button";
    next.className = "secondary";
    next.textContent = "Вперёд →";
    var sizeSelect = document.createElement("select");
    sizeSelect.setAttribute("aria-label", "Строк на странице");
    [25, 50, 100].forEach(function (size) {
      var option = document.createElement("option");
      option.value = size;
      option.textContent = size + " на странице";
      sizeSelect.appendChild(option);
    });
    sizeSelect.value = [25, 50, 100].indexOf(pageSize) >= 0 ? pageSize : 25;
    pageSize = Number(sizeSelect.value);
    previous.addEventListener("click", function () { page -= 1; apply(); });
    next.addEventListener("click", function () { page += 1; apply(); });
    sizeSelect.addEventListener("change", function () {
      pageSize = Number(sizeSelect.value);
      setParam("size", pageSize === 25 ? "" : pageSize);
      page = 1;
      apply();
    });
    pager.appendChild(count);
    pager.appendChild(previous);
    pager.appendChild(pageLabel);
    pager.appendChild(next);
    pager.appendChild(sizeSelect);
    var wrapper = table.closest(".scroll") || table;
    wrapper.insertAdjacentElement("afterend", pager);

    if (cardMode) table.classList.add("table-cards");
    originalRows.forEach(function (entry) {
      Array.prototype.forEach.call(entry.row.cells, function (cell, index) {
        if (columnTitles[index] !== undefined) cell.setAttribute("data-label", columnTitles[index]);
      });
    });

    var bar = null;
    if (cardMode) {
      bar = document.createElement("div");
      bar.className = "table-tools-bar";
      (table.closest(".scroll") || table).insertAdjacentElement("beforebegin", bar);
    }
    var mobileQuery = window.matchMedia ? window.matchMedia("(max-width: 720px)") : null;
    function placeTriggers() {
      var compact = Boolean(bar && mobileQuery && mobileQuery.matches);
      sortTriggers.forEach(function (trigger, columnIndex) {
        if (!trigger) return;
        if (compact) bar.appendChild(trigger);
        else triggerHeaders[columnIndex].appendChild(trigger);
      });
    }
    if (mobileQuery && mobileQuery.addEventListener) mobileQuery.addEventListener("change", placeTriggers);
    else if (mobileQuery && mobileQuery.addListener) mobileQuery.addListener(placeTriggers);
    placeTriggers();

    function columnIndexByLabel(label) {
      var wanted = normalized(label);
      for (var index = 0; index < columnLabels.length; index += 1) {
        if (columnLabels[index] === wanted && sortTriggers[index]) return index;
      }
      return -1;
    }

    function applyExact(columnIndex, value) {
      var current = filters[columnIndex] || {};
      filters[columnIndex] = {text: current.text || "", exact: value};
      setParam("exact_" + columnIndex, value);
      if (filterControls[columnIndex]) filterControls[columnIndex].value = value;
      sortTriggers[columnIndex].classList.toggle(
        "has-filter", Boolean(value || current.text));
    }

    var chipButtons = Array.prototype.slice.call(
      document.querySelectorAll('[data-table-filter="' + id + '"]'));

    function syncChips() {
      chipButtons.forEach(function (chip) {
        var columnIndex = columnIndexByLabel(chip.getAttribute("data-filter-column"));
        var current = columnIndex === -1 ? "" : (filters[columnIndex] || {}).exact || "";
        var active = current === (chip.getAttribute("data-filter-value") || "");
        chip.classList.toggle("is-active", active);
        chip.setAttribute("aria-pressed", active ? "true" : "false");
      });
    }

    chipButtons.forEach(function (chip) {
      chip.addEventListener("click", function () {
        var columnIndex = columnIndexByLabel(chip.getAttribute("data-filter-column"));
        if (columnIndex === -1) return;
        var value = chip.getAttribute("data-filter-value") || "";
        var current = (filters[columnIndex] || {}).exact || "";
        applyExact(columnIndex, current === value ? "" : value);
        page = 1;
        apply();
        syncChips();
      });
    });

    var initialColumn = columnIndexByLabel(table.getAttribute("data-initial-filter-column"));
    var initialValue = table.getAttribute("data-initial-filter-value") || "";
    if (initialColumn !== -1 && initialValue
        && !params.get(queryKey(id, "exact_" + initialColumn))) {
      applyExact(initialColumn, initialValue);
    }

    apply();
    syncChips();
  }

  tables.forEach(enhance);
})();
