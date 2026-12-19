/* Canvas-клиент длинных нард.
 *
 * Сервер присылает state + legal_moves.  Клиент только рисует доску,
 * выбирает шашку и отправляет один шаг; все правила проверяет сервер.
 */

(() => {
  "use strict";

  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  const params = new URLSearchParams(window.location.search);
  const PLAYER_LABEL = { white: "белые", black: "чёрные" };
  const PLAYER_SIGN = { white: 1, black: -1 };
  const PIPS = {
    1: [4],
    2: [0, 8],
    3: [0, 4, 8],
    4: [0, 2, 6, 8],
    5: [0, 2, 4, 6, 8],
    6: [0, 2, 3, 5, 6, 8],
  };

  const PREVIEW = {
    points: Array.from({ length: 24 }, (_, index) => {
      if (index === 0) return 15;
      if (index === 23) return -15;
      return 0;
    }),
    turn: "white",
    dice: null,
    remaining_dice: [],
    rolled: false,
    borne_off: { white: 0, black: 0 },
    winner: null,
  };

  const UI = {
    socket: null,
    snapshot: null,
    role: null,
    gameId: "",
    selected: null,
    pending: false,
    authFailed: false,
    manualClose: false,
    retryTimer: null,
    generation: 0,
    layout: null,
    dpr: 1,
    toastTimer: null,
  };

  const canvas = document.getElementById("board-canvas");
  const ctx = canvas ? canvas.getContext("2d") : null;
  const els = {
    canvas,
    roleBadge: document.getElementById("role-badge"),
    statusPill: document.getElementById("status-pill"),
    turnLabel: document.getElementById("turn-label"),
    whiteName: document.getElementById("white-name"),
    blackName: document.getElementById("black-name"),
    whiteOff: document.getElementById("white-off"),
    blackOff: document.getElementById("black-off"),
    playerWhite: document.getElementById("player-white"),
    playerBlack: document.getElementById("player-black"),
    dice: document.getElementById("dice"),
    diceCaption: document.getElementById("dice-caption"),
    roll: document.getElementById("roll"),
    hint: document.getElementById("hint"),
    moveActions: document.getElementById("move-actions"),
    toast: document.getElementById("toast"),
    gameId: document.getElementById("game-id"),
    userId: document.getElementById("user-id"),
    userName: document.getElementById("user-name"),
    connect: document.getElementById("connect"),
    devCreate: document.getElementById("dev-create"),
    devPanel: document.getElementById("dev-panel"),
    connectionDot: document.getElementById("connection-dot"),
  };

  const COLORS = {
    outer: "#080c0f",
    boardEdge: "#5b412a",
    boardLight: "#3a281b",
    boardDark: "#21160f",
    pointLight: "rgba(192, 145, 96, 0.82)",
    pointDark: "rgba(111, 69, 44, 0.9)",
    pointStroke: "rgba(10, 7, 4, 0.35)",
    gold: "#e8b45a",
    goldSoft: "rgba(232, 180, 90, 0.14)",
    teal: "#55c7b4",
    tealSoft: "rgba(85, 199, 180, 0.18)",
    text: "rgba(240, 229, 210, 0.78)",
    dim: "rgba(240, 229, 210, 0.38)",
    bar: "#0b1013",
    whiteChecker: ["#fffaf0", "#d6c8b1"],
    blackChecker: ["#62717a", "#171d21"],
    whiteOff: "#f3eee4",
    blackOff: "#2a343c",
  };

  // --------------------------------------------------------------------
  // Инициализация
  // --------------------------------------------------------------------

  function init() {
    if (!canvas || !ctx) return;

    bindEvents();
    setupIdentity();
    resizeCanvas();
    renderEmptyHud();

    if (typeof ResizeObserver !== "undefined") {
      const observer = new ResizeObserver(() => resizeCanvas());
      observer.observe(canvas.parentElement);
    } else {
      window.addEventListener("resize", resizeCanvas);
    }
  }

  function setupIdentity() {
    const queryGameId = params.get("game_id") || "";
    const startParam = (tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param) || "";
    const normalizedStart = startParam.startsWith("game_")
      ? startParam.slice(5)
      : startParam;
    UI.gameId = queryGameId || normalizedStart;
    els.gameId.value = UI.gameId;
    els.userId.value = params.get("user_id") || "";
    els.userName.value = params.get("username") || "";

    const hasTelegramAuth = !!(tg && tg.initData);
    if (hasTelegramAuth) {
      if (els.devPanel) els.devPanel.classList.add("hidden");
      try {
        tg.ready();
        tg.expand();
      } catch (_) {
        // В обычном браузере методы могут быть недоступны.
      }
      if (UI.gameId) {
        setTimeout(connect, 0);
      } else {
        setHint("Откройте игру по приглашению из Telegram.");
      }
      return;
    }

    if (els.devPanel) els.devPanel.open = true;
    if (UI.gameId && els.userId.value) {
      setTimeout(connect, 0);
    } else {
      setHint(
        UI.gameId
          ? "Укажите Telegram ID и нажмите «Подключиться»."
          : "Откройте приглашение или создайте dev-игру ниже."
      );
    }
  }

  function bindEvents() {
    els.roll.addEventListener("click", () => {
      if (!UI.snapshot || !UI.snapshot.can_roll || UI.pending) return;
      if (send({ type: "roll" })) {
        UI.pending = true;
        setHint("Кубики брошены, ждём ответ сервера…");
        renderControls();
      }
    });

    els.connect.addEventListener("click", () => connect());

    els.devCreate.addEventListener("click", createDevGame);

    canvas.addEventListener("click", (event) => {
      if (!UI.layout) return;
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const x = (event.clientX - rect.left) * (UI.layout.w / rect.width);
      const y = (event.clientY - rect.top) * (UI.layout.h / rect.height);
      handleBoardClick(x, y);
    });

    window.addEventListener("beforeunload", () => {
      UI.manualClose = true;
      if (UI.retryTimer) clearTimeout(UI.retryTimer);
      if (UI.socket) UI.socket.close();
    });

    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible" && UI.snapshot && UI.socket) {
        if (UI.socket.readyState === WebSocket.OPEN) {
          send({ type: "sync" });
        }
      }
    });
  }

  // --------------------------------------------------------------------
  // WebSocket
  // --------------------------------------------------------------------

  function buildWsUrl(gameId) {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const query = new URLSearchParams();
    if (tg && tg.initData) {
      query.set("initData", tg.initData);
    } else {
      const userId = els.userId.value.trim();
      if (!userId) return null;
      query.set("user_id", userId);
      query.set("username", els.userName.value.trim() || "Игрок");
    }
    return `${protocol}//${window.location.host}/ws/${encodeURIComponent(gameId)}?${query.toString()}`;
  }

  function connect() {
    const gameId = (els.gameId.value || UI.gameId || "").trim();
    if (!gameId) {
      showToast("Укажите ID партии", true);
      if (els.devPanel) els.devPanel.open = true;
      return;
    }

    const url = buildWsUrl(gameId);
    if (!url) {
      showToast("Укажите Telegram ID для локальной игры", true);
      if (els.devPanel) els.devPanel.open = true;
      return;
    }

    if (UI.retryTimer) {
      clearTimeout(UI.retryTimer);
      UI.retryTimer = null;
    }
    UI.manualClose = false;
    UI.authFailed = false;
    UI.gameId = gameId;
    els.gameId.value = gameId;

    const generation = ++UI.generation;
    if (UI.socket) {
      UI.manualClose = true;
      try { UI.socket.close(); } catch (_) { /* noop */ }
      UI.manualClose = false;
    }

    setConnectionDot("connecting");
    setStatusPill("Подключение", "");
    setHint("Подключаемся к партии…");

    let socket;
    try {
      socket = new WebSocket(url);
    } catch (_) {
      showToast("Не удалось открыть WebSocket", true);
      setConnectionDot("offline");
      return;
    }
    UI.socket = socket;

    socket.addEventListener("open", () => {
      if (generation !== UI.generation) return;
      setConnectionDot("online");
      UI.authFailed = false;
    });

    socket.addEventListener("message", (event) => {
      if (generation !== UI.generation) return;
      let message;
      try {
        message = JSON.parse(event.data);
      } catch (_) {
        showToast("Сервер прислал некорректный ответ", true);
        return;
      }
      handleMessage(message);
    });

    socket.addEventListener("close", (event) => {
      if (generation !== UI.generation) return;
      setConnectionDot("offline");
      UI.pending = false;
      if (UI.manualClose || UI.authFailed) return;
      setHint("Соединение потеряно. Переподключаемся…");
      showToast("Соединение потеряно", true);
      UI.retryTimer = setTimeout(() => {
        if (generation === UI.generation) connect();
      }, 2000);
    });

    socket.addEventListener("error", () => {
      if (generation !== UI.generation) return;
      setConnectionDot("offline");
    });
  }

  function handleMessage(message) {
    if (
      message.type === "state" ||
      message.type === "game_over" ||
      message.type === "game_aborted"
    ) {
      applySnapshot(message);
      if (message.type === "game_over") {
        showToast(winnerText(message.state));
      } else if (message.type === "game_aborted") {
        showToast(message.reason || "Партия прервана", true);
      }
      return;
    }

    if (message.type === "error") {
      UI.pending = false;
      renderControls();
      showToast(message.message || "Ошибка", true);
      if (message.code === "auth_failed" || message.code === "game_not_found") {
        UI.authFailed = true;
        setConnectionDot("offline");
        setHint(message.message || "Не удалось авторизоваться.");
      } else if (
        UI.socket &&
        UI.socket.readyState === WebSocket.OPEN &&
        ["illegal_move", "not_your_turn", "not_rolled", "game_not_active"].includes(
          message.code
        )
      ) {
        // Локальное состояние могло устареть — запросим свежий снапшот.
        send({ type: "sync" });
      }
      return;
    }

    if (message.type === "pong") return;
  }

  function send(payload) {
    if (!UI.socket || UI.socket.readyState !== WebSocket.OPEN) {
      showToast("Нет соединения с сервером", true);
      return false;
    }
    try {
      UI.socket.send(JSON.stringify(payload));
      return true;
    } catch (_) {
      showToast("Не удалось отправить ход", true);
      return false;
    }
  }

  function applySnapshot(message) {
    UI.snapshot = message;
    UI.role = message.you || "spectator";
    UI.selected = null;
    UI.pending = false;
    document.body.classList.toggle("spectator", UI.role === "spectator");

    updateHud();
    draw();
    renderControls();
    setHint(buildHint());
    renderMoveActions();
  }

  // --------------------------------------------------------------------
  // HUD
  // --------------------------------------------------------------------

  function currentState() {
    return (UI.snapshot && UI.snapshot.state) || PREVIEW;
  }

  function legalMoves() {
    if (!UI.snapshot || !Array.isArray(UI.snapshot.legal_moves)) return [];
    return UI.snapshot.legal_moves;
  }

  function isMyTurn() {
    const state = currentState();
    return (
      UI.role !== "spectator" &&
      UI.role !== null &&
      UI.snapshot &&
      UI.snapshot.status === "active" &&
      state.turn === UI.role
    );
  }

  function updateHud() {
    const state = currentState();
    const status = UI.snapshot ? UI.snapshot.status : "waiting";
    const players = (UI.snapshot && UI.snapshot.players) || {};
    const white = players.white || { name: "—", connected: false };
    const black = players.black || { name: "—", connected: false };

    els.whiteName.textContent = white.name || "—";
    els.blackName.textContent = black.name || "—";
    els.playerWhite.classList.toggle("connected", !!white.connected);
    els.playerBlack.classList.toggle("connected", !!black.connected);
    els.playerWhite.classList.toggle("active-turn", state.turn === "white" && status === "active");
    els.playerBlack.classList.toggle("active-turn", state.turn === "black" && status === "active");
    els.whiteOff.textContent = String(state.borne_off?.white ?? 0);
    els.blackOff.textContent = String(state.borne_off?.black ?? 0);

    const roleBadge = els.roleBadge;
    roleBadge.classList.remove("hidden");
    roleBadge.classList.toggle("spectator", UI.role === "spectator");
    if (UI.role === "spectator") {
      roleBadge.textContent = "Зритель";
    } else if (UI.role === "white" || UI.role === "black") {
      roleBadge.textContent = `Вы · ${PLAYER_LABEL[UI.role]}`;
    } else {
      roleBadge.textContent = "Наблюдатель";
    }

    setStatusPill(statusLabel(status), status);
    els.turnLabel.textContent = turnLabel(state, status);
    renderDice();
  }

  function statusLabel(status) {
    return {
      waiting: "Ожидание",
      active: "Игра",
      finished: "Завершена",
      aborted: "Прервана",
    }[status] || "Подключение";
  }

  function turnLabel(state, status) {
    if (status === "waiting") return "Ждём второго игрока";
    if (status === "aborted") return "Партия прервана";
    if (status === "finished") return winnerText(state);
    if (!UI.snapshot) return "—";
    if (UI.role === "spectator") return `Ход ${PLAYER_LABEL[state.turn]}`;
    if (state.turn === UI.role) return "Ваш ход";
    return `Ход ${PLAYER_LABEL[state.turn]}`;
  }

  function winnerText(state) {
    if (!state || !state.winner) return "Партия завершена";
    return `Победа: ${PLAYER_LABEL[state.winner] || state.winner}`;
  }

  function setStatusPill(text, status) {
    els.statusPill.textContent = text;
    els.statusPill.className = "status-pill";
    if (status === "active") els.statusPill.classList.add("active");
    if (status === "finished") els.statusPill.classList.add("finished");
    if (status === "aborted") els.statusPill.classList.add("aborted");
  }

  function buildHint() {
    if (!UI.snapshot) return "Подключитесь к партии.";
    if (UI.pending) return "Ход отправлен, ждём сервер…";
    const status = UI.snapshot.status;
    const state = currentState();

    if (UI.role === "spectator") {
      return "Режим зрителя: доска обновляется в реальном времени, ходить нельзя.";
    }
    if (status === "waiting") {
      return "Ждём второго игрока. Отправьте другу ссылку-приглашение.";
    }
    if (status === "aborted") {
      return "Партия прервана: игрок не вернулся вовремя. Рейтинг не изменён.";
    }
    if (status === "finished") {
      return winnerText(state);
    }
    if (state.turn !== UI.role) {
      return `Ход ${PLAYER_LABEL[state.turn]}. Можно наблюдать за доской.`;
    }
    if (UI.snapshot.can_roll) {
      return "Ваш бросок: нажмите «Бросить кубики».";
    }
    if (UI.snapshot.can_move) {
      if (UI.selected !== null) {
        return `Выбрана шашка на пункте ${UI.selected}. Выберите пункт назначения.`;
      }
      if (legalMoves().length) {
        return "Выберите шашку с подсветкой, затем пункт назначения.";
      }
      return "Легальных ходов нет — ход перейдёт сопернику.";
    }
    return "Ожидание действия соперника.";
  }

  function setHint(text) {
    els.hint.textContent = text;
  }

  function renderControls() {
    const canRoll = !!(UI.snapshot && UI.snapshot.can_roll) && !UI.pending;
    els.roll.disabled = !canRoll;
    if (UI.pending) {
      els.roll.textContent = "Проверяем…";
    } else if (canRoll) {
      els.roll.textContent = "Бросить кубики";
    } else if (UI.snapshot && UI.snapshot.can_move) {
      els.roll.textContent = "Сделайте ход";
    } else {
      els.roll.textContent = "Ожидание…";
    }
    canvas.classList.toggle(
      "interactive",
      !!(UI.snapshot && UI.snapshot.can_move && isMyTurn() && !UI.pending)
    );
  }

  function renderDice() {
    const state = currentState();
    els.dice.replaceChildren();
    const dice = state.dice;
    if (Array.isArray(dice) && dice.length === 2) {
      dice.forEach((value) => els.dice.appendChild(createDie(value)));
      const remaining = Array.isArray(state.remaining_dice)
        ? state.remaining_dice.length
        : 0;
      els.diceCaption.textContent = remaining
        ? `осталось ходов: ${remaining}`
        : "кубики разыграны";
    } else {
      els.dice.appendChild(createDie(null));
      els.dice.appendChild(createDie(null));
      els.diceCaption.textContent = "Бросок ещё не сделан";
    }
  }

  function createDie(value) {
    const die = document.createElement("div");
    die.className = "die";
    if (value === null || value === undefined) {
      die.classList.add("empty");
      die.setAttribute("aria-label", "кубик не брошен");
    } else {
      die.setAttribute("aria-label", `кубик ${value}`);
    }
    for (let index = 0; index < 9; index += 1) {
      const pip = document.createElement("span");
      pip.className = "pip";
      if (value && PIPS[value] && PIPS[value].includes(index)) {
        pip.classList.add("on");
      }
      die.appendChild(pip);
    }
    return die;
  }

  function renderEmptyHud() {
    els.whiteName.textContent = "—";
    els.blackName.textContent = "—";
    els.whiteOff.textContent = "0";
    els.blackOff.textContent = "0";
    els.roleBadge.classList.add("hidden");
    setStatusPill("Подключение", "");
    els.turnLabel.textContent = "—";
    renderDice();
    setHint(
      UI.gameId
        ? "Подключитесь к партии."
        : "Откройте приглашение или создайте dev-игру."
    );
  }

  function renderMoveActions() {
    els.moveActions.replaceChildren();
    if (UI.role === "spectator" || UI.selected === null) return;

    const bearMoves = legalMoves().filter(
      (move) => move.from === UI.selected && move.bear_off
    );
    if (bearMoves.length) {
      const bear = document.createElement("button");
      bear.type = "button";
      bear.textContent = "Выбросить шашку";
      bear.addEventListener("click", () => {
        if (!UI.pending) sendMove(bearMoves[0]);
      });
      els.moveActions.appendChild(bear);
    }

    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "cancel";
    cancel.textContent = "Отмена";
    cancel.addEventListener("click", () => {
      UI.selected = null;
      draw();
      setHint(buildHint());
      renderMoveActions();
    });
    els.moveActions.appendChild(cancel);
  }

  function showToast(text, isError = false) {
    els.toast.textContent = text;
    els.toast.classList.toggle("error", isError);
    els.toast.classList.add("show");
    if (UI.toastTimer) clearTimeout(UI.toastTimer);
    UI.toastTimer = setTimeout(() => {
      els.toast.classList.remove("show");
    }, 2600);
  }

  function setConnectionDot(mode) {
    els.connectionDot.classList.remove("online", "offline");
    if (mode === "online") els.connectionDot.classList.add("online");
    if (mode === "offline") els.connectionDot.classList.add("offline");
  }

  // --------------------------------------------------------------------
  // Клики по доске
  // --------------------------------------------------------------------

  function handleBoardClick(x, y) {
    if (!UI.snapshot) return;
    if (UI.role === "spectator") {
      showToast("Вы зритель — ходить нельзя");
      return;
    }
    if (UI.snapshot.status !== "active") {
      showToast("Партия ещё не активна или уже завершена");
      return;
    }
    if (UI.pending) return;
    if (!isMyTurn()) {
      showToast("Сейчас ход соперника");
      return;
    }
    if (!UI.snapshot.can_move) {
      showToast(UI.snapshot.can_roll ? "Сначала бросьте кубики" : "Сейчас нет доступных ходов");
      return;
    }

    if (isTrayPoint(x, y)) {
      handleTrayClick();
      return;
    }

    const point = pointAt(x, y);
    if (point === null) return;

    const movesFromPoint = legalMoves().filter((move) => move.from === point);

    if (UI.selected !== null) {
      const destinationMove = legalMoves().find(
        (move) => move.from === UI.selected && move.to === point
      );
      if (destinationMove) {
        sendMove(destinationMove);
        return;
      }
    }

    if (movesFromPoint.length) {
      UI.selected = UI.selected === point ? null : point;
      draw();
      setHint(buildHint());
      renderMoveActions();
      return;
    }

    if (UI.selected !== null) {
      showToast("Сюда ходить нельзя");
      return;
    }

    const own = currentState().points[point - 1] * PLAYER_SIGN[UI.role] || 0;
    if (own > 0) {
      showToast("У этой шашки нет легальных ходов");
    } else {
      showToast("Выберите шашку с подсветкой");
    }
  }

  function handleTrayClick() {
    if (UI.selected === null) {
      showToast("Сначала выберите шашку");
      return;
    }
    const bear = legalMoves().find(
      (move) => move.from === UI.selected && move.bear_off
    );
    if (!bear) {
      showToast("С этой шашки выброс невозможен");
      return;
    }
    sendMove(bear);
  }

  function sendMove(move) {
    if (UI.pending) return;
    const ok = send({
      type: "move",
      move: { from: move.from, to: move.to, die: move.die },
    });
    if (!ok) return;
    UI.pending = true;
    UI.selected = null;
    draw();
    setHint("Ход отправлен, проверяем на сервере…");
    renderControls();
    renderMoveActions();
  }

  // --------------------------------------------------------------------
  // Canvas: геометрия
  // --------------------------------------------------------------------

  function resizeCanvas() {
    if (!canvas || !ctx) return;
    const rect = canvas.getBoundingClientRect();
    const width = Math.max(280, rect.width || canvas.clientWidth || 280);
    const height = Math.max(190, rect.height || canvas.clientHeight || 190);
    const dpr = Math.min(2.5, window.devicePixelRatio || 1);
    UI.dpr = dpr;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    UI.layout = buildLayout(width, height);
    draw();
  }

  function buildLayout(width, height) {
    const pad = Math.max(6, Math.min(14, width * 0.014));
    const trayGap = Math.max(6, Math.min(10, width * 0.012));
    const trayWidth = Math.max(52, Math.min(92, width * 0.125));
    const boardX = pad;
    const boardY = pad;
    const boardWidth = Math.max(190, width - pad * 2 - trayWidth - trayGap);
    const boardHeight = height - pad * 2;
    const barHeight = Math.max(20, Math.min(36, boardHeight * 0.08));
    const rowHeight = (boardHeight - barHeight) / 2;
    const pointWidth = boardWidth / 12;
    const topY = boardY;
    const barY = topY + rowHeight;
    const bottomY = barY + barHeight;
    const trayX = boardX + boardWidth + trayGap;
    return {
      w: width,
      h: height,
      pad,
      boardX,
      boardY,
      boardWidth,
      boardHeight,
      barY,
      barHeight,
      topY,
      rowHeight,
      bottomY,
      pointWidth,
      trayX,
      trayWidth: width - pad - trayX,
    };
  }

  function pointColumn(point) {
    return point >= 13 ? point - 13 : 12 - point;
  }

  function isTopPoint(point) {
    return point >= 13;
  }

  function pointCenterX(point) {
    const L = UI.layout;
    return L.boardX + (pointColumn(point) + 0.5) * L.pointWidth;
  }

  function pointAt(x, y) {
    const L = UI.layout;
    if (!L) return null;
    if (x < L.boardX || x >= L.boardX + L.boardWidth) return null;
    const column = Math.floor((x - L.boardX) / L.pointWidth);
    if (column < 0 || column > 11) return null;
    if (y >= L.topY && y < L.topY + L.rowHeight) {
      return 13 + column;
    }
    if (y >= L.bottomY && y < L.bottomY + L.rowHeight) {
      return 12 - column;
    }
    return null;
  }

  function isTrayPoint(x, y) {
    const L = UI.layout;
    if (!L) return false;
    return (
      x >= L.trayX - 3 &&
      x <= L.trayX + L.trayWidth + 2 &&
      y >= L.boardY &&
      y <= L.boardY + L.boardHeight
    );
  }

  // --------------------------------------------------------------------
  // Canvas: отрисовка
  // --------------------------------------------------------------------

  function draw() {
    if (!UI.layout || !ctx) return;
    const L = UI.layout;
    const state = currentState();

    ctx.clearRect(0, 0, L.w, L.h);
    drawBase(L);
    drawHomeZones(L);
    drawAllPoints(L);
    drawBar(L);
    drawTray(L, state);
    drawHighlights(L);
    drawAllCheckers(L, state);
    drawPointLabels(L);
    drawSelection(L);
    drawTrayBearHighlight(L);
  }

  function drawBase(L) {
    roundRectPath(2, 2, L.w - 4, L.h - 4, 16);
    ctx.fillStyle = COLORS.outer;
    ctx.fill();

    const gradient = ctx.createLinearGradient(
      L.boardX,
      L.boardY,
      L.boardX + L.boardWidth,
      L.boardY + L.boardHeight
    );
    gradient.addColorStop(0, COLORS.boardLight);
    gradient.addColorStop(0.5, COLORS.boardDark);
    gradient.addColorStop(1, "#2b1b11");
    roundRectPath(
      L.boardX - 3,
      L.boardY - 3,
      L.boardWidth + 6,
      L.boardHeight + 6,
      10
    );
    ctx.fillStyle = gradient;
    ctx.fill();
    ctx.strokeStyle = "rgba(232, 180, 90, 0.34)";
    ctx.lineWidth = 1;
    ctx.stroke();

    ctx.save();
    ctx.strokeStyle = "rgba(255, 255, 255, 0.035)";
    ctx.lineWidth = 1;
    for (let i = 1; i < 6; i += 1) {
      const y = L.boardY + (L.boardHeight / 6) * i;
      ctx.beginPath();
      ctx.moveTo(L.boardX + 2, y);
      ctx.lineTo(L.boardX + L.boardWidth - 2, y);
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawHomeZones(L) {
    const homeX = L.boardX + 6 * L.pointWidth;
    const homeWidth = 6 * L.pointWidth;

    roundRectPath(homeX, L.bottomY + 1, homeWidth, L.rowHeight - 2, 6);
    ctx.fillStyle = "rgba(232, 180, 90, 0.055)";
    ctx.fill();

    roundRectPath(homeX, L.topY + 1, homeWidth, L.rowHeight - 2, 6);
    ctx.fillStyle = "rgba(85, 199, 180, 0.05)";
    ctx.fill();

    ctx.save();
    ctx.strokeStyle = "rgba(232, 180, 90, 0.15)";
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 5]);
    ctx.beginPath();
    ctx.moveTo(homeX, L.topY + 4);
    ctx.lineTo(homeX, L.bottomY + L.rowHeight - 4);
    ctx.stroke();
    ctx.restore();
  }

  function drawAllPoints(L) {
    for (let point = 13; point <= 24; point += 1) drawPoint(point, true);
    for (let point = 12; point >= 1; point -= 1) drawPoint(point, false);
  }

  function drawPoint(point, top) {
    const L = UI.layout;
    const column = pointColumn(point);
    const x0 = L.boardX + column * L.pointWidth + 1.5;
    const x1 = x0 + L.pointWidth - 3;
    const mid = (x0 + x1) / 2;
    const baseY = top ? L.topY + 1 : L.bottomY + L.rowHeight - 1;
    const tipY = top ? L.topY + L.rowHeight - 2 : L.bottomY + 2;

    ctx.beginPath();
    ctx.moveTo(x0, baseY);
    ctx.lineTo(x1, baseY);
    ctx.lineTo(mid, tipY);
    ctx.closePath();
    ctx.fillStyle = point % 2 === 0 ? COLORS.pointLight : COLORS.pointDark;
    ctx.fill();
    ctx.strokeStyle = COLORS.pointStroke;
    ctx.lineWidth = 1;
    ctx.stroke();
  }

  function drawBar(L) {
    roundRectPath(
      L.boardX,
      L.barY + 2,
      L.boardWidth,
      L.barHeight - 4,
      5
    );
    ctx.fillStyle = COLORS.bar;
    ctx.fill();
    ctx.strokeStyle = "rgba(255, 255, 255, 0.055)";
    ctx.stroke();

    ctx.save();
    ctx.fillStyle = "rgba(240, 229, 210, 0.26)";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.font = `600 ${Math.max(7, Math.min(9, L.barHeight * 0.28))}px "Segoe UI", system-ui, sans-serif`;
    ctx.fillText("БАР · 0 : 0    счётчик", L.boardX + L.boardWidth / 2, L.barY + L.barHeight / 2);
    ctx.restore();
  }

  function drawTray(L, state) {
    roundRectPath(L.trayX, L.boardY, L.trayWidth, L.boardHeight, 8);
    ctx.fillStyle = "#10181c";
    ctx.fill();
    ctx.strokeStyle = "rgba(255, 255, 255, 0.08)";
    ctx.stroke();

    const half = L.boardHeight / 2;
    drawTrayHalf(
      L.trayX,
      L.boardY,
      L.trayWidth,
      half,
      "БЕЛЫЕ",
      state.borne_off?.white || 0,
      COLORS.whiteOff
    );
    drawTrayHalf(
      L.trayX,
      L.boardY + half,
      L.trayWidth,
      half,
      "ЧЁРНЫЕ",
      state.borne_off?.black || 0,
      COLORS.blackOff
    );

    ctx.save();
    ctx.strokeStyle = "rgba(255,255,255,0.06)";
    ctx.beginPath();
    ctx.moveTo(L.trayX + 6, L.boardY + half);
    ctx.lineTo(L.trayX + L.trayWidth - 6, L.boardY + half);
    ctx.stroke();
    ctx.restore();
  }

  function drawTrayHalf(x, y, width, height, label, count, color) {
    ctx.save();
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillStyle = "rgba(240, 229, 210, 0.42)";
    ctx.font = `700 ${Math.max(7, Math.min(9, width * 0.13))}px "Segoe UI", system-ui, sans-serif`;
    ctx.fillText(label, x + width / 2, y + height * 0.22);

    ctx.fillStyle = color;
    ctx.font = `800 ${Math.max(18, Math.min(28, width * 0.38))}px "Segoe UI", system-ui, sans-serif`;
    ctx.fillText(String(count), x + width / 2, y + height * 0.53);

    ctx.fillStyle = "rgba(240, 229, 210, 0.27)";
    ctx.font = `500 ${Math.max(6, Math.min(8, width * 0.12))}px "Segoe UI", system-ui, sans-serif`;
    ctx.fillText("выброшено", x + width / 2, y + height * 0.79);
    ctx.restore();
  }

  function drawHighlights(L) {
    if (!UI.snapshot || !UI.snapshot.can_move || UI.role === "spectator") return;
    const moves = legalMoves();
    if (!moves.length) return;

    const sources = new Set(moves.map((move) => move.from));
    const targets = new Set(
      moves.filter((move) => move.to !== null).map((move) => move.to)
    );

    sources.forEach((point) => {
      drawPointOverlay(point, COLORS.goldSoft, COLORS.gold, [3, 3]);
    });
    targets.forEach((point) => {
      drawPointOverlay(point, COLORS.tealSoft, COLORS.teal, [3, 4]);
    });
  }

  function drawPointOverlay(point, fill, stroke, dash) {
    const L = UI.layout;
    const top = isTopPoint(point);
    const column = pointColumn(point);
    const x0 = L.boardX + column * L.pointWidth + 1.5;
    const x1 = x0 + L.pointWidth - 3;
    const mid = (x0 + x1) / 2;
    const baseY = top ? L.topY + 1 : L.bottomY + L.rowHeight - 1;
    const tipY = top ? L.topY + L.rowHeight - 2 : L.bottomY + 2;

    ctx.save();
    ctx.beginPath();
    ctx.moveTo(x0, baseY);
    ctx.lineTo(x1, baseY);
    ctx.lineTo(mid, tipY);
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();
    ctx.setLineDash(dash);
    ctx.strokeStyle = stroke;
    ctx.lineWidth = 1.2;
    ctx.stroke();
    ctx.restore();
  }

  function drawAllCheckers(L, state) {
    for (let point = 1; point <= 24; point += 1) {
      drawCheckersAt(point, L, state);
    }
  }

  function drawCheckersAt(point, L, state) {
    const value = state.points[point - 1] || 0;
    const count = Math.abs(value);
    if (!count) return;
    const owner = value > 0 ? "white" : "black";
    const top = isTopPoint(point);
    const centerX = pointCenterX(point);
    const labelSpace = Math.max(16, Math.min(24, L.pointWidth * 0.72));
    const available = L.rowHeight - labelSpace - 8;
    const columns = count > 6 ? 2 : 1;
    const rows = Math.ceil(count / columns);
    const maxRadius = Math.min(L.pointWidth * 0.22, 9);
    const radius = Math.max(
      2,
      Math.min(maxRadius, (available / rows - 1.4) / 2)
    );
    const startY = top
      ? L.topY + labelSpace + radius
      : L.bottomY + L.rowHeight - labelSpace - radius;
    const direction = top ? 1 : -1;

    for (let index = 0; index < count; index += 1) {
      const row = Math.floor(index / columns);
      const column = index % columns;
      const x =
        centerX +
        (columns === 2 ? (column === 0 ? -1 : 1) * (radius + 0.7) : 0);
      const y = startY + direction * row * (radius * 2 + 1.15);
      drawChecker(x, y, radius, owner);
    }
  }

  function drawChecker(x, y, radius, owner) {
    const palette =
      owner === "white" ? COLORS.whiteChecker : COLORS.blackChecker;
    const gradient = ctx.createRadialGradient(
      x - radius * 0.4,
      y - radius * 0.45,
      radius * 0.1,
      x,
      y,
      radius
    );
    gradient.addColorStop(0, palette[0]);
    gradient.addColorStop(1, palette[1]);

    ctx.save();
    ctx.beginPath();
    ctx.arc(x, y, radius, 0, Math.PI * 2);
    ctx.fillStyle = gradient;
    ctx.fill();
    ctx.strokeStyle = "rgba(0, 0, 0, 0.48)";
    ctx.lineWidth = Math.max(0.7, radius * 0.12);
    ctx.stroke();

    if (radius > 3.2) {
      ctx.beginPath();
      ctx.arc(x, y, radius * 0.68, 0, Math.PI * 2);
      ctx.strokeStyle =
        owner === "white"
          ? "rgba(120, 95, 60, 0.25)"
          : "rgba(255, 255, 255, 0.12)";
      ctx.lineWidth = 0.7;
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawPointLabels(L) {
    for (let point = 1; point <= 24; point += 1) {
      const top = isTopPoint(point);
      const x = pointCenterX(point);
      const y = top ? L.topY + 10 : L.bottomY + L.rowHeight - 10;
      ctx.save();
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.font = `700 ${Math.max(7, Math.min(10, L.pointWidth * 0.3))}px "Segoe UI", system-ui, sans-serif`;
      ctx.fillStyle = "rgba(247, 235, 216, 0.58)";
      ctx.shadowColor = "rgba(0,0,0,0.65)";
      ctx.shadowBlur = 3;
      ctx.fillText(String(point), x, y);
      if (point === 1 || point === 24) {
        ctx.beginPath();
        ctx.arc(x - L.pointWidth * 0.34, y, 1.7, 0, Math.PI * 2);
        ctx.fillStyle = COLORS.gold;
        ctx.fill();
      }
      ctx.restore();
    }
  }

  function drawSelection(L) {
    if (UI.selected === null) return;
    drawPointOverlay(UI.selected, "rgba(232, 180, 90, 0.14)", COLORS.gold, []);
    const top = isTopPoint(UI.selected);
    const column = pointColumn(UI.selected);
    const x0 = L.boardX + column * L.pointWidth + 1.5;
    const x1 = x0 + L.pointWidth - 3;
    const mid = (x0 + x1) / 2;
    const baseY = top ? L.topY + 1 : L.bottomY + L.rowHeight - 1;
    const tipY = top ? L.topY + L.rowHeight - 2 : L.bottomY + 2;

    ctx.save();
    ctx.beginPath();
    ctx.moveTo(x0, baseY);
    ctx.lineTo(x1, baseY);
    ctx.lineTo(mid, tipY);
    ctx.closePath();
    ctx.strokeStyle = COLORS.gold;
    ctx.lineWidth = 2.2;
    ctx.shadowColor = "rgba(232, 180, 90, 0.55)";
    ctx.shadowBlur = 8;
    ctx.stroke();
    ctx.restore();
  }

  function drawTrayBearHighlight(L) {
    if (UI.selected === null) return;
    const bear = legalMoves().some(
      (move) => move.from === UI.selected && move.bear_off
    );
    if (!bear) return;
    ctx.save();
    roundRectPath(L.trayX - 1, L.boardY - 1, L.trayWidth + 2, L.boardHeight + 2, 9);
    ctx.strokeStyle = COLORS.teal;
    ctx.lineWidth = 2;
    ctx.setLineDash([5, 4]);
    ctx.stroke();
    ctx.restore();
    ctx.save();
    ctx.textAlign = "center";
    ctx.fillStyle = COLORS.teal;
    ctx.font = `800 ${Math.max(7, Math.min(9, L.trayWidth * 0.13))}px "Segoe UI", system-ui, sans-serif`;
    ctx.fillText("ВЫБРОС", L.trayX + L.trayWidth / 2, L.boardY + L.boardHeight - 4);
    ctx.restore();
  }

  function roundRectPath(x, y, width, height, radius) {
    const r = Math.min(radius, width / 2, height / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + width - r, y);
    ctx.quadraticCurveTo(x + width, y, x + width, y + r);
    ctx.lineTo(x + width, y + height - r);
    ctx.quadraticCurveTo(x + width, y + height, x + width - r, y + height);
    ctx.lineTo(x + r, y + height);
    ctx.quadraticCurveTo(x, y + height, x, y + height - r);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
  }

  // --------------------------------------------------------------------
  // Dev-создание партии
  // --------------------------------------------------------------------

  async function createDevGame() {
    let userId = Number(els.userId.value.trim());
    if (!Number.isFinite(userId) || userId <= 0) {
      userId = Math.floor(100000 + Math.random() * 900000);
      els.userId.value = String(userId);
    }
    if (!els.userName.value.trim()) {
      els.userName.value = `Игрок ${userId}`;
    }
    const query = new URLSearchParams({
      telegram_id: String(userId),
      username: els.userName.value.trim(),
    });
    try {
      const response = await fetch(`/api/dev/games?${query.toString()}`, {
        method: "POST",
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      UI.gameId = data.game_id;
      els.gameId.value = data.game_id;
      showToast("Dev-игра создана");
      connect();
    } catch (error) {
      showToast("Dev-режим выключен или сервер недоступен", true);
    }
  }

  init();
})();
