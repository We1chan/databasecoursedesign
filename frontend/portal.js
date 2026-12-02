const root = document.querySelector("#root"),
  notice = document.querySelector("#notice"),
  dialog = document.querySelector("#detail");
const pages = {
  week: "我的课表",
  choose: "选课中心",
  results: "已选课程",
  account: "个人中心",
};
const symbols = { week: "▦", choose: "⊕", results: "≡", account: "◎" };
const days = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const kinds = { REQUIRED: "必修", ELECTIVE: "选修", FREE_ELECTIVE: "自由选修" };
const studyTypes = { FIRST: "初修", RETAKE: "重修", MAKEUP_STUDY: "补修" };
const academicStates = { ACTIVE: "在读", SUSPENDED: "休学", WITHDRAWN: "退学", GRADUATED: "毕业", COMPLETED: "结业" };
const roundTime = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", dateStyle: "short", timeStyle: "short",
});
const messages = {
  INVALID_CREDENTIALS: "账号或密码有误",
  WRONG_CURRENT_PASSWORD: "当前密码不正确",
  SECTION_FULL: "该班名额已满",
  TIMETABLE_CONFLICT: "与现有课表冲突",
  LUNCH_BREAK_CONFLICT: "与午休排课规则冲突",
  CREDIT_LIMIT: "超过轮次学分上限",
  DUPLICATE_COURSE: "同学期已选这门课程",
  SELECTION_UNAVAILABLE: "轮次已关闭或当前不可操作",
  STUDENT_INACTIVE: "当前学籍状态无法选课",
  INVALID_INPUT: "请检查输入内容",
};
let user,
  terms = [],
  periods = [],
  profile,
  term,
  week = 1,
  campus = "",
  round = 0,
  version = 0;
let mode = matchMedia("(max-width:720px)").matches ? "list" : "grid";
const html = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const brand =
  '<span class="brand"><i aria-hidden="true"><b></b><b></b><b></b></i>学序</span>';
const page = () =>
  Object.hasOwn(pages, location.hash.slice(1))
    ? location.hash.slice(1)
    : "week";
const option = (v, label, selected) =>
  `<option value="${html(v)}" ${selected ? "selected" : ""}>${html(label)}</option>`;
const field = (label, content) => `<label>${label}${content}</label>`;
const select = (id, label, opts) =>
  `<select id="${id}" aria-label="${label}">${opts}</select>`;
function flash(msg) {
  notice.textContent = msg;
  notice.classList.add("visible");
  clearTimeout(flash.timer);
  flash.timer = setTimeout(() => notice.classList.remove("visible"), 4500);
}
async function api(path, method = "GET", body) {
  const headers = { Accept: "application/json" };
  if (body) headers["Content-Type"] = "application/json";
  if (user && method !== "GET") headers["X-CSRF-Token"] = user.csrf_token;
  const r = await fetch("/api/v1" + path, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
    credentials: "same-origin",
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({}));
    if (r.status === 401 && user && path != "/auth/login") {
      user = null;
      version++;
      dialog.close();
      login();
      flash("会话已结束，请重新登录");
    }
    const e = new Error(
      messages[err.error?.code] ||
        { 401: "请先登录", 403: "当前账号没有此权限", 503: "数据库暂时不可用" }[
          r.status
        ] ||
        "操作未完成，请重试",
    );
    e.status = r.status;
    throw e;
  }
  return (await r.json()).data;
}
function login() {
  root.innerHTML = `<main class="login"><div class="login-image"><div class="photo-brand">${brand}<span>学生教务</span></div><div class="photo-caption">课程与学业<br><em>学生工作台</em></div></div><section class="login-form"><form id="login-form"><div class="minor">学生教务系统</div><h1>账号登录</h1>${field("教务账号", '<input name="name" required maxlength="64" autocomplete="username" placeholder="请输入账号">')}${field("密码", '<input name="password" type="password" autocomplete="current-password" required placeholder="请输入密码">')}<p role="alert" class="form-error"></p><button class="primary">进入工作台 <span>→</span></button></form></section></main>`;
  root.querySelector("form").onsubmit = async (ev) => {
    ev.preventDefault();
    const f = ev.currentTarget;
    f.querySelector("button").disabled = true;
    try {
      const data = new FormData(f);
      user = await api("/auth/login", "POST", {
        login_name: data.get("name"),
        password: data.get("password"),
      });
      await init();
    } catch (e) {
      f.querySelector("[role=alert]").textContent = e.message;
    } finally {
      f.querySelector("button").disabled = false;
    }
  };
}
function day0() {
  return Date.parse(term.starts_on + "T00:00:00Z");
}
function today() {
  return Date.parse(
    new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" }).format(
      new Date(),
    ) + "T00:00:00Z",
  );
}
function nowWeek() {
  return Math.max(
    0,
    Math.min(term.week_count, Math.floor((today() - day0()) / 604800000) + 1),
  );
}
function dateOf(d) {
  return new Date(day0() + ((week - 1) * 7 + d) * 86400000)
    .toISOString()
    .slice(5, 10)
    .replace("-", ".");
}
function initialError(e) {
  root.innerHTML = `<main class="card fallback"><h1>暂时无法打开工作台</h1><p>${html(e.message)}</p><button id="retry">重新加载</button></main>`;
  document.querySelector("#retry").onclick = () => location.reload();
}
async function logout() {
  await api("/auth/session", "DELETE");
  user = null;
  version++;
  term = null;
  campus = "";
  round = 0;
  dialog.close();
  login();
}
async function init() {
  if (!user.roles.includes("STUDENT")) {
    root.innerHTML = `<main class="card fallback">${brand}<h1>学生工作台</h1><p>请使用具备学生权限的账号。</p><button id="exit">切换账号</button></main>`;
    document.querySelector("#exit").onclick = () =>
      logout().catch((e) => flash(e.message));
    return;
  }
  try {
    [terms, periods, profile] = await Promise.all([
      api("/catalog/terms"),
      api("/catalog/periods"),
      api("/me/study-profile"),
    ]);
    term = terms.find((t) => t.is_current) || terms[0];
    week = term ? nowWeek() : 1;
    await render();
  } catch (e) {
    if (user) initialError(e);
  }
}
function shell() {
  const nav = Object.entries(pages)
    .map(
      ([key, label]) =>
        `<a href="#${key}" ${page() === key ? 'aria-current="page"' : ""}><b aria-hidden="true">${symbols[key]}</b>${label}</a>`,
    )
    .join("");
  root.innerHTML = `<header><div class="head-inner">${brand}<span class="division">学生教务</span><div class="head-end"><span class="dot"></span><span>${html(user.display_name)}</span><button id="exit">退出</button></div></div></header><div class="layout"><aside><small>工作台</small><nav>${nav}</nav></aside><main class="workspace"><div class="heading"><div><p class="minor">学生工作台 <span>/</span> ${pages[page()]}</p><h1>${pages[page()]}</h1></div>${term && page() !== "account" ? select("term", "学期", terms.map((t) => option(t.term_code, t.term_code, t === term)).join("")) : ""}</div><section id="body" aria-live="polite">正在读取…</section></main></div>`;
  document.querySelector("#exit").onclick = () =>
    logout().catch((e) => flash(e.message));
  if (document.querySelector("#term"))
    document.querySelector("#term").onchange = (e) => {
      term = terms.find((t) => t.term_code === e.target.value);
      week = nowWeek();
      round = 0;
      render();
    };
}
const empty = (text) => `<p class="empty">${html(text)}</p>`;
function person() {
  return `<section class="person card"><div class="person-art"></div><div class="person-info"><span class="avatar">${html((user.display_name || "学").slice(-1))}</span><h3>${html(user.display_name)}</h3><p>${html(profile?.major_name || "学生")} · ${html(profile?.entry_year || "—")} 级</p><dl><dt>学号</dt><dd>${html(user.student_no)}</dd><dt>学院</dt><dd>${html(profile?.department_name || "—")}</dd><dt>学籍状态</dt><dd>${html(academicStates[profile?.academic_state] || "—")}</dd><dt>行政班</dt><dd>${html(profile?.class_name || "—")}</dd></dl></div></section>`;
}
function weekLabel(list) {
  return list?.length ? "第 " + list.join("、") + " 周" : "周次未设置";
}
function details(c) {
  document.querySelector("#detail-content").innerHTML =
    `<p class="minor">课程详情</p><h2>${html(c.course_name)}</h2><dl>${[
      ["课程代码", c.course_code],
      ["学分", c.offered_credits],
      ["课程属性", kinds[c.course_attribute] || "未设置"],
      ["上课班级", c.class_nos.join("、") || "不限班级"],
      ["校区", c.campus_name],
      [
        "上课时间",
        weekLabel(c.weeks) +
          " · " +
          days[c.day_of_week - 1] +
          " " +
          c.first_period +
          "–" +
          c.last_period +
          " 节",
      ],
      ["上课地点", [c.building, c.room_name].filter(Boolean).join(" · ")],
    ]
      .map(([k, v]) => `<dt>${k}</dt><dd>${html(v)}</dd>`)
      .join("")}</dl>`;
  dialog.showModal();
}
function calendar(cards, slots) {
  const num = Math.max(
    1,
    ...slots.map((x) => x.period_no),
    ...cards.map((x) => x.last_period),
  );
  const labels = Array.from({ length: num }, (_, i) => {
    const slot = slots.find((x) => x.period_no === i + 1);
    return `<div class="time" style="grid-row:${i + 2};grid-column:1"><strong>${String(i + 1).padStart(2, "0")}</strong><small>${html(slot?.starts_at || "")}</small></div>`;
  });
  const blocks = cards.map(
    (c, i) =>
      `<button class="lesson" data-course="${i}" style="grid-column:${c.day_of_week + 1};grid-row:${c.first_period + 1}/span ${c.last_period - c.first_period + 1}"><strong>${html(c.course_name)}</strong><small>${html(c.room_name)}</small></button>`,
  );
  return `<div class="grid-scroll" tabindex="0" aria-label="可横向滚动的周课表"><div class="grid" style="--rows:${num}"><div class="day">节次</div>${days.map((d, i) => `<div class="day"><b>${d}</b><small>${dateOf(i)}</small></div>`).join("")}${labels.join("")}${blocks.join("")}</div></div>`;
}
function weekView(all, selected) {
  const campuses = [
    ...new Map(
      [...all, ...periods].map((c) => [c.campus_code, c.campus_name]),
    ).entries(),
  ];
  if (!campuses.some(([k]) => campus === k))
    campus =
      all[0]?.campus_code ||
      campuses.find(([k]) => k === "MAIN")?.[0] ||
      campuses[0]?.[0] ||
      "";
  const cards = all.filter((x) => x.campus_code === campus),
    slots = periods.filter((p) => p.campus_code === campus);
  const buttons = cards
    .map(
      (c, i) =>
        `<button class="list-row" data-course="${i}"><span>${days[c.day_of_week - 1]} · ${c.first_period}–${c.last_period} 节</span><strong>${html(c.course_name)}</strong><small>${html(c.building)} · ${html(c.room_name)}</small></button>`,
    )
    .join("");
  return {
    cards,
    markup: `<div class="columns"><section class="card schedule"><div class="week-banner"><div><p>教学周</p><h2>第 <em>${String(week).padStart(2, "0")}</em> 周</h2><span>${dateOf(0)} — ${dateOf(6)}</span></div><div class="arrows"><button aria-label="上一周" data-week="-1" ${week <= 0 ? "disabled" : ""}>‹</button><button id="this-week">本周</button><button aria-label="下一周" data-week="1" ${week >= term.week_count ? "disabled" : ""}>›</button></div></div><div class="tools">${select("campus", "校区", campuses.map(([k, n]) => option(k, n, k === campus)).join(""))}<div class="seg">${["grid", "list"].map((m, i) => `<button data-mode="${m}" aria-pressed="${mode === m}">${["周视图", "列表"][i]}</button>`).join("")}</div></div>${!cards.length ? empty(week === 0 ? "开学前一周，暂无教学安排" : "本周在该校区没有上课安排") : ""}${mode === "grid" ? calendar(cards, slots) : buttons}</section><div class="rail">${person()}<section class="card rail-card"><h3>学期课程</h3><div class="figures"><div><strong>${selected.length}</strong><span>已选课程</span></div><div><strong>${Number(selected.reduce((n, c) => n + Number(c.offered_credits), 0).toFixed(2))}</strong><span>已选学分</span></div></div><a href="#choose">进入选课中心 <b>↗</b></a></section></div></div>`,
  };
}
function accountView(policy) {
  const { min_length, max_length } = policy;
  return `<div class="columns"><section class="card form-card"><h2>修改密码</h2><form id="password">${field("当前密码", '<input type="password" name="old" autocomplete="current-password" required>')}${field(`新密码（${min_length}–${max_length} 个字符）`, '<input type="password" name="next" autocomplete="new-password" required>')}<button class="primary">保存新密码</button></form></section>${person()}</div>`;
}
async function render() {
  const id = ++version;
  shell();
  const area = document.querySelector("#body");
  const termQuery = "?term=" + encodeURIComponent(term?.term_code || "");
  try {
    if (page() === "account") {
      // An older API can still serve these static files during a local upgrade.
      let policy = user.password_policy;
      if (!policy) {
        const schema = await fetch("/openapi.json").then((response) => response.json());
        const field = schema.components.schemas.PasswordChange.properties.new_password;
        policy = { min_length: field.minLength, max_length: field.maxLength };
      }
      if (id !== version) return;
      area.innerHTML = accountView(policy);
      const form = area.querySelector("#password");
      const next = form.elements.next;
      const { min_length, max_length } = policy;
      function validateLength() {
        const length = Array.from(next.value).length;
        const invalid = length && (length < min_length || length > max_length);
        next.setCustomValidity(invalid ? `请输入 ${min_length} 至 ${max_length} 个字符` : "");
      }
      next.oninput = validateLength;
      form.onsubmit = async (e) => {
        e.preventDefault();
        validateLength();
        if (!form.reportValidity()) return;
        const f = e.currentTarget,
          data = new FormData(f);
        await act(f.querySelector("button"), async () => {
          await api("/auth/password", "PATCH", {
            old_password: data.get("old"),
            new_password: data.get("next"),
          });
          user = null;
          version++;
          login();
          flash("密码已更新，请重新登录");
        });
      };
      return;
    }
    if (!term) {
      area.innerHTML = empty("暂无可查询的学期");
      return;
    }
    if (page() === "week") {
      const [all, selected] = await Promise.all([
        week === 0 ? [] : api("/me/timetable" + termQuery + "&week=" + week),
        api("/me/selections" + termQuery),
      ]);
      if (id !== version) return;
      const view = weekView(all, selected);
      area.innerHTML = view.markup;
      area
        .querySelectorAll("[data-course]")
        .forEach(
          (b) =>
            (b.onclick = () => details(view.cards[Number(b.dataset.course)])),
        );
      area.querySelectorAll("[data-week]").forEach(
        (b) =>
          (b.onclick = () => {
            week += Number(b.dataset.week);
            render();
          }),
      );
      area.querySelector("#this-week").onclick = () => {
        week = nowWeek();
        render();
      };
      area.querySelector("#campus").onchange = (e) => {
        campus = e.target.value;
        render();
      };
      area.querySelectorAll("[data-mode]").forEach(
        (b) =>
          (b.onclick = () => {
            mode = b.dataset.mode;
            render();
          }),
      );
      return;
    }
    if (page() === "results") {
      const courses = await api("/me/selections" + termQuery);
      if (id !== version) return;
      area.innerHTML = `<section class="card data-card"><h2>选课结果 <small>${courses.length} 门</small></h2>${courses.map((c) => `<article class="course-row"><div><small>${html(c.offering_no)}</small><h3>${html(c.course_name)}</h3><p>${html(c.teachers || "授课教师待定")} · ${html(studyTypes[c.study_type] || "修读类型待核对")} · ${c.is_exempt ? "已获准免听" : "未免听"}</p></div><b>${html(c.offered_credits)} 学分</b></article>`).join("") || empty("本学期暂无已选课程")}</section>`;
      return;
    }
    const rounds = await api("/selection/rounds" + termQuery);
    if (id !== version) return;
    const active =
      rounds.find((r) => r.round_id === round) ||
      rounds.find((r) => r.is_open) ||
      rounds[0];
    if (!active) {
      area.innerHTML = empty("本学期暂无选课轮次");
      return;
    }
    round = active.round_id;
    const endpoint = "/selection/rounds/" + round + "/sections",
      choices = await api(endpoint);
    if (id !== version) return;
    area.innerHTML = `<section class="card data-card"><div class="tools"><h2>可选教学班</h2>${select("round", "选课轮次", rounds.map((r) => option(r.round_id, r.round_name, r === active)).join(""))}</div><p>${active.is_open ? "选课开放中" : "当前轮次未开放"}</p><p>选课时间（北京时间） ${roundTime.format(new Date(active.starts_at + "Z"))} 至 ${roundTime.format(new Date(active.ends_at + "Z"))}</p>${
      choices
        .map((c, i) => {
          const enrolled = c.enrollment_state === "ENROLLED";
          return `<article class="course-row"><div><small>${html(c.offering_no)}</small><h3>${html(c.course_name)}</h3><p>${html(c.offered_credits)} 学分 · 已选 ${c.enrolled_count} / ${c.capacity} 人</p></div><button data-choice="${i}" ${!active.is_open || (!enrolled && c.enrolled_count >= c.capacity) ? "disabled" : ""}>${enrolled ? "退选" : c.enrolled_count >= c.capacity ? "已满" : "选课"}</button></article>`;
        })
        .join("") || empty("本轮没有适用的教学班")
    }</section>`;
    area.querySelector("#round").onchange = (e) => {
      round = Number(e.target.value);
      render();
    };
    area.querySelectorAll("[data-choice]").forEach(
      (b) =>
        (b.onclick = () =>
          act(b, async () => {
            const c = choices[Number(b.dataset.choice)],
              drop = c.enrollment_state === "ENROLLED";
            if (drop && !confirm("确认退选「" + c.course_name + "」？")) return;
            await api(endpoint + "/" + c.section_id + "/enrollment", "PUT", {
              action: drop ? "DROP" : "SELECT",
            });
            flash(drop ? "已退选" : "选课成功");
            await render();
          })),
    );
  } catch (e) {
    if (id === version && user) {
      area.innerHTML = `<div class="empty">${html(e.message)} <button id="reload">重试</button></div>`;
      area.querySelector("#reload").onclick = render;
    }
  }
}
async function act(b, fn) {
  b.disabled = true;
  try {
    await fn();
  } catch (e) {
    flash(e.message);
  } finally {
    b.disabled = false;
  }
}
window.addEventListener("hashchange", () => {
  if (user?.roles.includes("STUDENT")) render();
});
api("/auth/me")
  .then((s) => {
    user = s;
    return init();
  })
  .catch((e) => {
    if (e.status === 401) login();
    else initialError(e);
  });
