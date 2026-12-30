const app = {
  currentWaiter: null,
  enteredPin: "",
  pendingTarget: "dinein", // "dinein" | "recall" | "backoffice"
  
  tableGroups: [],
  activeGroupId: 1,
  allTables: [],
  selectedTable: null,
  guestCount: 4,
  menuGroups: [],
  activeMenuGroupId: 1,
  currentMenuItems: [],
  orderItems: [], // [ { item_id, name, unit_price, quantity, modifiers: [] } ]
  currentOrderId: null,
  selectedTicketItemIndex: -1,
  taxRate: 15.0, // Dynamic from DB
  
  // Pending modifier workflow
  pendingItem: null,
  modifierSteps: [],
  currentModStepIndex: 0,
  currentSelectedModsForStep: [],

  // Cancel & Reduce flow state
  cancelPinEntered: "",
  cancelAuthorizedEmployee: null,
  pendingCancelAction: null, // "reduce" | "cancel_line"
  reduceSelectedIndex: 0,
  reduceSnapshot: null,
  cancelIsLoss: false,
  cancelReason: "",
  reasonCapsLock: true,
  qtyInputStr: "",
  pendingQuantity: 1,

  // Recall screen state
  recallFilter: "all",
  recallSearchText: "",
  recallSearchMode: "account", // "account" | "order"
  allRecallOrders: [],
  currentRevisadaOrder: null,

  // Mobile Mode state (per-device via localStorage, toggled in Oficina)
  mobileMode: false,
  mobileOrderTab: "menu", // "menu" | "ticket" | "actions"
  fontSizeMode: "normal", // "normal" | "large" | "xlarge"
  deviceReceiptPrinter: "", // "" = predeterminada del servidor
  draftOrderKey: null,      // Clave estable de idempotencia por borrador de comanda
  draftCreatedAt: 0,        // Marca de tiempo del borrador actual (evita envíos zombi horas después)
  _isSubmittingOrder: false,
  
  init() {
    this.mobileMode = (localStorage.getItem('aldelo_mobile_mode') === '1');
    this.fontSizeMode = localStorage.getItem('aldelo_font_size') || 'normal';
    this.deviceReceiptPrinter = localStorage.getItem('aldelo_device_receipt_printer') || '';
    this.applyMobileMode();
    this.applyFontSize();
    this.updateClock();
    setInterval(() => this.updateClock(), 1000);
    this.checkNetworkInfo();
    this.setupKeyboard();

    // Si la tablet se desbloquea tras >25 min con un borrador viejo en pantalla, limpiarlo para evitar duplicados fantasma
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && this.draftCreatedAt > 0) {
        const ageMs = Date.now() - this.draftCreatedAt;
        if (ageMs > 25 * 60 * 1000) {
          this.resetDraftOrder();
          this.orderItems = [];
          this.currentOrderId = null;
          this.currentWaiter = null;
          this.showScreen('screen-home');
          this.showToast('Sesión anterior expirada por inactividad', true);
        }
      }
    });
  },

  ensureDraftOrderKey() {
    if (!this.draftOrderKey) {
      if (window.crypto && typeof window.crypto.randomUUID === 'function') {
        this.draftOrderKey = window.crypto.randomUUID();
      } else {
        this.draftOrderKey = 'ord-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
      }
      this.draftCreatedAt = Date.now();
    }
    return this.draftOrderKey;
  },

  resetDraftOrder() {
    this.draftOrderKey = null;
    this.draftCreatedAt = 0;
  },

  getPrintCheckQuery() {
    return this.deviceReceiptPrinter
      ? `?printer_name=${encodeURIComponent(this.deviceReceiptPrinter)}`
      : '';
  },

  async loadDeviceReceiptPrinters(showFeedback = false) {
    const sel = document.getElementById('bo-device-receipt-printer');
    if (!sel) return;
    try {
      const res = await fetch('/api/backoffice/printers');
      if (!res.ok) return;
      const data = await res.json();
      const installed = Array.isArray(data.installed_printers) ? data.installed_printers : [];
      const current = this.deviceReceiptPrinter || '';
      sel.innerHTML = '<option value="">(Predeterminada del servidor)</option>';
      installed.forEach(pName => {
        const opt = document.createElement('option');
        opt.value = pName;
        opt.textContent = pName;
        sel.appendChild(opt);
      });
      if (current && !installed.includes(current)) {
        const opt = document.createElement('option');
        opt.value = current;
        opt.textContent = `${current} (guardada)`;
        sel.appendChild(opt);
      }
      sel.value = current;
      if (showFeedback) {
        this.showToast(`🖨️ ${installed.length} impresoras cargadas del servidor`);
      }
    } catch (_) {
      if (showFeedback) {
        this.showToast('No se pudo obtener la lista de impresoras', true);
      }
    }
  },

  setDeviceReceiptPrinterFromBo(printerName) {
    this.deviceReceiptPrinter = (printerName || '').trim();
    localStorage.setItem('aldelo_device_receipt_printer', this.deviceReceiptPrinter);
    this.showToast(
      this.deviceReceiptPrinter
        ? `🖨️ Precuenta de esta tablet: ${this.deviceReceiptPrinter}`
        : '🖨️ Precuenta restaurada a la impresora predeterminada del servidor'
    );
  },

  async testDeviceReceiptPrinter() {
    try {
      const q = this.getPrintCheckQuery();
      const res = await fetch(`/api/printers/test-receipt${q}`, { method: 'POST' });
      const data = await res.json();
      if (data.success) {
        this.showToast(`✅ Prueba enviada a: ${data.printer_name || data.printer}`);
      } else {
        this.showToast(data.detail || 'Error al imprimir prueba', true);
      }
    } catch (e) {
      this.showToast('Error de conexión al probar impresora', true);
    }
  },

  applyFontSize() {
    const valid = ['normal', 'large', 'xlarge'];
    const mode = valid.includes(this.fontSizeMode) ? this.fontSizeMode : 'normal';
    this.fontSizeMode = mode;
    document.body.classList.remove('font-large', 'font-xlarge');
    if (mode === 'large') document.body.classList.add('font-large');
    if (mode === 'xlarge') document.body.classList.add('font-xlarge');

    valid.forEach(m => {
      const btn = document.getElementById(`bo-font-${m}`);
      if (!btn) return;
      if (m === mode) {
        btn.style.background = '#16a34a';
        btn.style.color = '#ffffff';
      } else {
        btn.style.background = '#ffffff';
        btn.style.color = '#0f172a';
      }
    });
  },

  setFontSizeFromBo(mode) {
    const valid = ['normal', 'large', 'xlarge'];
    this.fontSizeMode = valid.includes(mode) ? mode : 'normal';
    localStorage.setItem('aldelo_font_size', this.fontSizeMode);
    this.applyFontSize();
    const labels = { normal: 'Normal (100%)', large: 'Grande (120%)', xlarge: 'Extra Grande (135%)' };
    this.showToast(`🔎 Tamaño de letra: ${labels[this.fontSizeMode]}`);
  },

  applyMobileMode() {
    document.body.classList.toggle('mobile-mode', !!this.mobileMode);
    document.body.dataset.mobileTab = this.mobileOrderTab || 'menu';
    const chk = document.getElementById('bo-mobile-mode-chk');
    if (chk) chk.checked = !!this.mobileMode;
    const lbl = document.getElementById('bo-mobile-mode-label');
    if (lbl) {
      lbl.textContent = this.mobileMode ? 'ACTIVADO' : 'Desactivado';
      lbl.style.color = this.mobileMode ? '#00e676' : '#a0b5d0';
    }
  },

  toggleMobileModeFromBo(enabled) {
    this.mobileMode = !!enabled;
    localStorage.setItem('aldelo_mobile_mode', this.mobileMode ? '1' : '0');
    this.applyMobileMode();
    this.showToast(
      this.mobileMode
        ? '📱 Modo Móvil ACTIVADO en este dispositivo'
        : '💻 Modo Tablet restaurado en este dispositivo'
    );
  },

  setMobileOrderTab(tab) {
    const valid = ['menu', 'ticket', 'actions'];
    const next = valid.includes(tab) ? tab : 'menu';
    this.mobileOrderTab = next;
    document.body.dataset.mobileTab = next;
    ['menu', 'ticket', 'actions'].forEach(t => {
      const btn = document.getElementById(`mob-tab-${t}`);
      if (btn) btn.classList.toggle('active', t === next);
    });
  },

  toggleMobileRecallSearch(forceState) {
    const screen = document.getElementById('screen-recall');
    if (!screen) return;
    const isOpen = (typeof forceState === 'boolean')
      ? forceState
      : !screen.classList.contains('mob-search-open');
    screen.classList.toggle('mob-search-open', isOpen);
    const btn = document.getElementById('mob-recall-search-btn');
    if (btn) btn.classList.toggle('active-top', isOpen);
  },

  setupKeyboard() {
    window.addEventListener('keydown', (e) => {
      const cancelPinModal = document.getElementById('modal-cancel-pin');
      if (cancelPinModal && cancelPinModal.classList.contains('active')) {
        if (e.key >= '0' && e.key <= '9') {
          this.cancelPinPress(e.key);
        } else if (e.key === 'Backspace') {
          this.cancelPinBackspace();
        } else if (e.key === 'Enter') {
          e.preventDefault();
          this.submitCancelPin();
        } else if (e.key === 'Escape') {
          this.closeCancelPinModal();
        }
        return;
      }

      const reasonModal = document.getElementById('modal-cancel-reason');
      if (reasonModal && reasonModal.classList.contains('active')) {
        if (e.key === 'Enter') {
          e.preventDefault();
          this.reasonFinish();
        } else if (e.key === 'Escape') {
          e.preventDefault();
          this.reasonCancel();
        }
        return;
      }

      const lossModal = document.getElementById('modal-cancel-loss');
      if (lossModal && lossModal.classList.contains('active')) {
        if (e.key === 'Escape') {
          e.preventDefault();
          this.cancelLossAbort();
        }
        return;
      }

      const qtyModal = document.getElementById('modal-quantity');
      if (qtyModal && qtyModal.classList.contains('active')) {
        if (e.key >= '0' && e.key <= '9') {
          this.qtyPress(e.key);
        } else if (e.key === 'Backspace') {
          this.qtyBackspace();
        } else if (e.key === 'Enter') {
          e.preventDefault();
          this.confirmQuantity();
        } else if (e.key === 'Escape') {
          this.qtyCancel();
        }
        return;
      }

      const pinScreen = document.getElementById('screen-pin');
      if (pinScreen && pinScreen.classList.contains('active')) {
        if (e.key >= '0' && e.key <= '9') {
          this.pinPress(e.key);
        } else if (e.key === 'Backspace') {
          this.pinBackspace();
        } else if (e.key === 'Enter') {
          this.submitPin();
        } else if (e.key === 'Escape') {
          this.pinClear();
        }
        return;
      }

      const recallScreen = document.getElementById('screen-recall');
      if (recallScreen && recallScreen.classList.contains('active')) {
        if (e.key >= '0' && e.key <= '9') {
          this.recallTypeDigit(e.key);
        } else if (e.key === 'Backspace') {
          this.recallBackspace();
        } else if (e.key === 'Enter') {
          this.recallSearchSubmit();
        } else if (e.key === 'Escape') {
          this.recallClearSearch();
        }
        return;
      }
    });
  },

  async checkNetworkInfo() {
    try {
      const res = await fetch('/api/info');
      const data = await res.json();
      const stationId = data.station_id || 16;
      this.activeStationId = stationId;
      const stEl = document.getElementById('status-network');
      if (stEl && data.local_ip) {
        stEl.textContent = `Station ${stationId} (${data.local_ip})`;
      }
      if (data.database_name) {
        const dbEl = document.getElementById('home-db-status');
        if (dbEl) dbEl.textContent = `Estación ${stationId} (${data.database_name.replace('.mdb', '')})`;
      }
      const orderStEl = document.getElementById('order-station-status');
      if (orderStEl) orderStEl.textContent = `Estación ${stationId}`;
      if (data.tax_rate) {
        this.taxRate = parseFloat(data.tax_rate);
        const lblTax = document.getElementById('lbl-tax-rate');
        if (lblTax) lblTax.textContent = `Impuesto (${this.taxRate}%):`;
      }
      if (typeof data.track_guest_number === 'boolean') {
        this.trackGuestNumber = data.track_guest_number;
      }
      if (data.ui_buttons) {
        this.uiButtons = { ...this.uiButtons, ...data.ui_buttons };
      }
      this.applyUiButtonsVisibility();
    } catch (e) {
      console.warn("Could not fetch server info", e);
      this.applyUiButtonsVisibility();
    }
  },

  uiButtons: {
    reorder: false,
    discounts: true,
    surcharge: false,
    hold: true,
    details: false,
    weight: false,
    pager: false,
    credit: false,
    discount_order: false,
    misc: false
  },

  applyUiButtonsVisibility() {
    document.querySelectorAll('[data-ui-btn]').forEach(el => {
      const key = el.getAttribute('data-ui-btn');
      if (key in this.uiButtons) {
        el.style.display = this.uiButtons[key] ? '' : 'none';
      }
    });
  },

  populateBoUiButtonsForm() {
    Object.keys(this.uiButtons).forEach(key => {
      const chk = document.getElementById(`bo-ui-${key}`);
      if (chk) chk.checked = !!this.uiButtons[key];
    });
    this.applyMobileMode();
    this.applyFontSize();
    this.loadDeviceReceiptPrinters(false);
  },

  setBoUiButtonsPreset(preset) {
    const defaults = {
      reorder: false,
      discounts: true,
      surcharge: false,
      hold: true,
      details: false,
      weight: false,
      pager: false,
      credit: false,
      discount_order: false,
      misc: false
    };
    Object.keys(defaults).forEach(key => {
      const chk = document.getElementById(`bo-ui-${key}`);
      if (chk) chk.checked = (preset === 'all') ? true : defaults[key];
    });
  },

  async saveBoUiButtons(silent = false) {
    const buttons = {};
    Object.keys(this.uiButtons).forEach(key => {
      const chk = document.getElementById(`bo-ui-${key}`);
      if (chk) buttons[key] = chk.checked;
    });
    try {
      const res = await fetch('/api/backoffice/ui-buttons', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ buttons })
      });
      if (res.ok) {
        const data = await res.json();
        this.uiButtons = { ...this.uiButtons, ...(data.buttons || buttons) };
        this.applyUiButtonsVisibility();
        if (!silent) this.showToast("Botones del comandero actualizados");
      }
    } catch (e) {
      if (!silent) this.showToast("Error al guardar visibilidad de botones", true);
    }
  },

  updateClock() {
    const now = new Date();
    const timeStr = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    const fullDateStr = now.toLocaleDateString() + " " + timeStr;

    const elTicket = document.getElementById('ticket-time-now');
    if (elTicket) elTicket.textContent = timeStr;

    const elHome = document.getElementById('home-clock');
    if (elHome) elHome.textContent = fullDateStr;

    const elOrder = document.getElementById('order-clock');
    if (elOrder) elOrder.textContent = fullDateStr;
  },

  showScreen(screenId) {
    this.activeScreenId = screenId;
    if (screenId === 'screen-home') {
      // SIEMPRE que se regrese al inicio: solicitar código para ingresar a meseros y revisar
      this.currentWaiter = null;
      this.pendingTarget = null;
      this.enteredPin = "";
      this.selectedTable = null;
      this.currentOrderId = null;
      this.orderItems = [];
      this.resetDraftOrder();
      const disp = document.getElementById('pin-display');
      if (disp) disp.textContent = "";
    }
    document.querySelectorAll('.screen').forEach(s => s.classList.remove('active'));
    const sc = document.getElementById(screenId);
    if (sc) sc.classList.add('active');
  },

  goHome() {
    this.showScreen('screen-home');
  },

  // --- NAVIGATION WITH PIN ROUTING ---
  startDineIn() {
    this.pendingTarget = "mesas";
    this.promptPin("Ingrese Código de Acceso (Mesas)");
  },

  startRecall() {
    this.pendingTarget = "revisar";
    this.promptPin("Ingrese Código de Acceso (Revisar Órdenes)");
  },

  startBackOffice() {
    this.pendingTarget = "backoffice";
    this.promptPin("Ingrese Código de Gerente (Oficina)");
  },

  promptPin(titleText) {
    this.enteredPin = "";
    this.updatePinDisplay();
    const titleEl = document.getElementById('pin-title-txt');
    if (titleEl) titleEl.textContent = titleText;
    const subEl = document.getElementById('pin-sub-header');
    if (subEl) subEl.textContent = titleText;
    this.showScreen('screen-pin');
  },

  // --- TOAST NOTIFICATION ---
  showToast(message, isError = false) {
    const el = document.getElementById('pos-toast');
    const msgEl = document.getElementById('toast-msg');
    const iconEl = document.getElementById('toast-icon');
    if (!el) return;

    msgEl.textContent = message;
    iconEl.textContent = isError ? '⚠️' : '✅';
    el.className = `pos-toast show ${isError ? 'error' : ''}`;

    if (this._toastTimer) clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => {
      el.classList.remove('show');
    }, 2200);
  },

  // --- PIN KEYPAD ACTIONS ---
  pinPress(digit) {
    if (this.enteredPin.length < 8) {
      this.enteredPin += digit;
      this.updatePinDisplay();
    }
  },

  pinBackspace() {
    this.enteredPin = this.enteredPin.slice(0, -1);
    this.updatePinDisplay();
  },

  pinClear() {
    this.enteredPin = "";
    this.updatePinDisplay();
  },

  updatePinDisplay() {
    const el = document.getElementById('pin-display');
    if (el) {
      el.textContent = "•".repeat(this.enteredPin.length);
    }
  },

  async showWaitersHelp() {
    try {
      const res = await fetch('/api/auth/employees-summary');
      if (res.ok) {
        const emps = await res.json();
        const names = emps.map(e => `${e.first_name} (${e.is_manager ? 'Gerente' : 'Mesero'})`).join(' | ');
        this.showToast(`Personal en BD: ${names}`);
        return;
      }
    } catch (e) {}
    this.showToast("PIN 1: Administrador (Acceso Máximo / Oficina) | PIN 2: Ken");
  },

  async submitPin() {
    if (!this.enteredPin) {
      this.showToast("Ingrese PIN de acceso", true);
      return;
    }
    await this.tryAutoAuth(true);
  },

  async tryAutoAuth(isExplicitSubmit = false) {
    if (!this.enteredPin) return;

    try {
      const res = await fetch('/api/auth/pin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          pin: this.enteredPin,
          action: this.pendingTarget || "mesas"
        })
      });

      if (res.ok) {
        const data = await res.json();
        this.currentWaiter = data.employee;
        const target = this.pendingTarget;
        this.enteredPin = "";
        this.updatePinDisplay();

        if (target === "backoffice") {
          this.showScreen('screen-backoffice');
          this.loadBackOfficePrinters();
        } else if (target === "revisar") {
          await this.openRecallScreen();
        } else {
          // Default: Mesas / Dine-In
          await this.loadTableGroups();
          await this.loadTables();
          this.showScreen('screen-tables');
        }
      } else {
        if (isExplicitSubmit) {
          const err = await res.json();
          this.showToast(err.detail || "Código de acceso incorrecto", true);
          this.pinClear();
        }
      }
    } catch (e) {
      if (isExplicitSubmit) {
        this.showToast("Error de conexión al validar código", true);
      }
    }
  },

  logout() {
    this.currentWaiter = null;
    this.enteredPin = "";
    this.updatePinDisplay();
    this.showScreen('screen-home');
  },

  // --- BACK OFFICE PRINTER CONFIGURATION (ALDELO OFICIAL) ---
  currentBoMainTab: 'receipt',
  selectedBoStation: null,

  switchBoMainTab(tabName) {
    this.currentBoMainTab = tabName;
    
    // Update tab pills
    const tabs = ['receipt', 'packer', 'kitchen-bar', 'label', 'report', 'ui-buttons', 'other'];
    tabs.forEach(t => {
      const el = document.getElementById(`bo-tab-${t}`);
      if (el) {
        if (t === tabName) el.classList.add('active');
        else el.classList.remove('active');
      }
    });

    // Update panels
    const pReceipt = document.getElementById('bo-panel-receipt');
    const pKitchenBar = document.getElementById('bo-panel-kitchen-bar');
    const pUiButtons = document.getElementById('bo-panel-ui-buttons');
    const pOther = document.getElementById('bo-panel-other');
    const pPlaceholder = document.getElementById('bo-panel-placeholder');

    if (pReceipt) pReceipt.style.display = 'none';
    if (pKitchenBar) pKitchenBar.style.display = 'none';
    if (pUiButtons) pUiButtons.style.display = 'none';
    if (pOther) pOther.style.display = 'none';
    if (pPlaceholder) pPlaceholder.style.display = 'none';

    if (tabName === 'receipt') {
      if (pReceipt) pReceipt.style.display = 'block';
    } else if (tabName === 'kitchen-bar') {
      if (pKitchenBar) pKitchenBar.style.display = 'block';
    } else if (tabName === 'ui-buttons') {
      if (pUiButtons) pUiButtons.style.display = 'block';
      this.populateBoUiButtonsForm();
    } else if (tabName === 'other') {
      if (pOther) pOther.style.display = 'block';
      this.loadBoDatabases();
    } else {
      if (pPlaceholder) {
        pPlaceholder.style.display = 'block';
        const titles = {
          'packer': 'Impresora del Empaquetador',
          'label': 'Impresora de Etiquetas',
          'report': 'Impresora de Reportes'
        };
        const titleEl = document.getElementById('bo-placeholder-title');
        const descEl = document.getElementById('bo-placeholder-desc');
        if (titleEl) titleEl.textContent = titles[tabName] || 'Ajustes de Impresora';
        if (descEl) descEl.textContent = `Los parámetros para ${titles[tabName] || 'esta opción'} se configuran en la base de datos de POS T.`;
      }
    }

    // Update test button text
    const btnTest = document.getElementById('bo-btn-test-action');
    if (btnTest) {
      if (tabName === 'receipt') {
        btnTest.textContent = 'Fuente de Información / Probar Recibo';
      } else if (tabName === 'kitchen-bar') {
        btnTest.textContent = 'Fuente de Información / Probar Cocina';
      } else {
        btnTest.textContent = 'Fuente de Información';
      }
    }
  },

  async loadBoDatabases() {
    try {
      const res = await fetch('/api/backoffice/databases');
      const data = await res.json();
      const nameEl = document.getElementById('bo-db-current-name');
      const pathEl = document.getElementById('bo-db-current-path');
      const badgeEl = document.getElementById('bo-db-mode-badge');
      const selEl = document.getElementById('bo-db-select');
      const inputEl = document.getElementById('bo-db-manual-path');

      if (nameEl) nameEl.textContent = data.current_name || '(Sin detectar)';
      if (pathEl) pathEl.textContent = data.current_path || '-';
      if (badgeEl) {
        badgeEl.textContent = data.manual_database_path ? 'Base Fija Manual' : 'Automática (POS T)';
        badgeEl.style.background = data.manual_database_path ? '#fef3c7' : '#dcfce7';
        badgeEl.style.color = data.manual_database_path ? '#92400e' : '#166534';
      }
      if (inputEl) inputEl.value = data.current_path || '';

      if (selEl) {
        selEl.innerHTML = '';
        const list = data.detected || [];
        if (list.length === 0) {
          const opt = document.createElement('option');
          opt.value = '';
          opt.textContent = '-- No se detectaron bases locales (escribe la ruta abajo) --';
          selEl.appendChild(opt);
        } else {
          list.forEach(item => {
            const opt = document.createElement('option');
            opt.value = item.path;
            const tags = [];
            if (item.has_ldb) tags.push('EN USO');
            if (item.is_demo) tags.push('DEMO');
            if (item.sources && item.sources.length) tags.push(item.sources.join(', '));
            opt.textContent = `${item.name}${tags.length ? ' [' + tags.join(' | ') + ']' : ''} — ${item.path}`;
            if (data.current_path && item.path.toLowerCase() === data.current_path.toLowerCase()) {
              opt.selected = true;
            }
            selEl.appendChild(opt);
          });
        }
      }
    } catch (e) {
      this.showToast('Error al cargar bases de datos', true);
    }
  },

  onBoDbSelectChange(val) {
    const inputEl = document.getElementById('bo-db-manual-path');
    if (inputEl && val) inputEl.value = val;
  },

  async saveBoDatabase(manualMode) {
    const inputEl = document.getElementById('bo-db-manual-path');
    const pathVal = inputEl ? inputEl.value.trim() : '';
    if (manualMode && !pathVal) {
      this.showToast('Selecciona o escribe la ruta del archivo .mdb', true);
      return;
    }
    try {
      const res = await fetch('/api/backoffice/database', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          database_path: pathVal,
          manual_database_path: !!manualMode
        })
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || 'No se pudo cambiar la base de datos');
      }
      this.showToast(`✅ Base activa: ${data.current_name}`);
      await this.loadBoDatabases();
      await this.checkNetworkInfo();
      await this.loadBackOfficePrinters();
    } catch (e) {
      this.showToast(e.message || 'Error al guardar base de datos', true);
    }
  },

  changeBoStation(stationId) {
    this.selectedBoStation = parseInt(stationId);
    this.loadBackOfficePrinters(this.selectedBoStation);
  },

  async loadBackOfficePrinters(targetStationId = null) {
    try {
      const url = targetStationId ? `/api/backoffice/printers?station_id=${targetStationId}` : '/api/backoffice/printers';
      const res = await fetch(url);
      const data = await res.json();
      
      const current = data.current || {};
      const receipt = current.receipt || {};
      const kitchenList = current.kitchen || [];
      const bar = current.bar || {};
      const installed = data.installed_printers || [];
      const presets = data.presets || [];
      
      this.selectedBoStation = data.selected_station_id;

      // Update Back Office Title and active badge
      const titleHeader = document.getElementById('bo-title-header');
      if (titleHeader) {
        titleHeader.textContent = `Ajustes de Estación - Estación ${data.selected_station_id} (POS T Back Office)`;
      }
      const badge = document.getElementById('bo-station-badge');
      if (badge) {
        badge.style.display = (data.selected_station_id === data.active_station_id) ? 'inline-block' : 'none';
      }

      // Populate Station Dropdown
      const stSelect = document.getElementById('bo-select-station');
      if (stSelect && data.available_stations) {
        stSelect.innerHTML = "";
        data.available_stations.forEach(s => {
          const opt = document.createElement('option');
          opt.value = s;
          const isAct = (s === data.active_station_id);
          opt.textContent = isAct ? `Estación ${s} (PC Actual) ★` : `Estación ${s}`;
          if (s === data.selected_station_id) opt.selected = true;
          stSelect.appendChild(opt);
        });
      }

      // Populate printers dropdown helper
      const fillPrinters = (selId, currentVal) => {
        const sel = document.getElementById(selId);
        if (!sel) return;
        sel.innerHTML = '<option value="No Printer Attached">No Printer Attached</option>';
        installed.forEach(p => {
          const opt = document.createElement('option');
          opt.value = p;
          opt.textContent = p;
          if (p === currentVal) opt.selected = true;
          sel.appendChild(opt);
        });
      };

      // Populate presets dropdown helper
      const fillPresets = (selId, currentVal) => {
        const sel = document.getElementById(selId);
        if (!sel) return;
        sel.innerHTML = "";
        presets.forEach(pr => {
          const opt = document.createElement('option');
          opt.value = pr.id;
          opt.textContent = pr.name;
          if (String(pr.id) === String(currentVal)) opt.selected = true;
          sel.appendChild(opt);
        });
      };

      // Fill Receipt Printer (Aldelo Foto Oficial)
      fillPrinters('bo-receipt-printer', receipt.name || 'No Printer Attached');
      fillPresets('bo-receipt-type', receipt.type || '20021');

      // Fill all 6 kitchen stations
      for (let i = 1; i <= 6; i++) {
        const kData = kitchenList.find(k => k.id === i) || { title: "", name: "No Printer Attached", type: "20006" };
        const titleInput = document.getElementById(`bo-k${i}-title`);
        if (titleInput) {
          titleInput.value = kData.title || "";
        }
        fillPrinters(`bo-k${i}-printer`, kData.name);
        fillPresets(`bo-k${i}-type`, kData.type);
      }

      // Fill Bar
      const barTitleInput = document.getElementById('bo-bar-title');
      if (barTitleInput) barTitleInput.value = bar.title || "Bar";
      fillPrinters('bo-bar-printer', bar.name);
      fillPresets('bo-bar-type', bar.type);

      // Load UI Buttons visibility settings
      try {
        const uiRes = await fetch('/api/backoffice/ui-buttons');
        if (uiRes.ok) {
          const uiData = await uiRes.json();
          if (uiData.buttons) {
            this.uiButtons = { ...this.uiButtons, ...uiData.buttons };
            this.applyUiButtonsVisibility();
            this.populateBoUiButtonsForm();
          }
        }
      } catch (e) {}

    } catch (e) {
      this.showToast("Error cargando ajustes Back Office", true);
    }
  },

  switchBoTab(tabName) {
    document.getElementById('bo-panel-kitchen').style.display = (tabName === 'kitchen') ? 'block' : 'none';
    document.getElementById('bo-panel-bar').style.display = (tabName === 'bar') ? 'block' : 'none';

    document.getElementById('bo-subtab-kitchen').className = `bo-subtab-btn ${tabName === 'kitchen' ? 'active' : ''}`;
    document.getElementById('bo-subtab-bar').className = `bo-subtab-btn ${tabName === 'bar' ? 'active' : ''}`;
  },

  async saveBackOfficePrinters() {
    // Si estamos en la pestaña Botones Comandero, guardar visibilidad directamente
    if (this.currentBoMainTab === 'ui-buttons') {
      await this.saveBoUiButtons(false);
      return;
    }
    // También sincronizar botones en segundo plano si fueron editados
    await this.saveBoUiButtons(true);

    // 1. Receipt Printer
    const receiptEl = document.getElementById('bo-receipt-printer');
    const receiptTypeEl = document.getElementById('bo-receipt-type');
    const receipt_printer = {
      name: receiptEl ? receiptEl.value : "No Printer Attached",
      type: receiptTypeEl ? receiptTypeEl.value : "20021"
    };

    // 2. Kitchen Printers
    const kitchen_printers = [];
    for (let i = 1; i <= 6; i++) {
      const titleEl = document.getElementById(`bo-k${i}-title`);
      const printerEl = document.getElementById(`bo-k${i}-printer`);
      const typeEl = document.getElementById(`bo-k${i}-type`);
      kitchen_printers.push({
        id: i,
        title: titleEl ? titleEl.value.trim() : "",
        name: printerEl ? printerEl.value : "No Printer Attached",
        type: typeEl ? typeEl.value : "20006"
      });
    }

    // 3. Bar Printer
    const barTitleEl = document.getElementById('bo-bar-title');
    const barPrinterEl = document.getElementById('bo-bar-printer');
    const barTypeEl = document.getElementById('bo-bar-type');
    const bar_printer = {
      title: barTitleEl ? barTitleEl.value.trim() : "Bar",
      name: barPrinterEl ? barPrinterEl.value : "No Printer Attached",
      type: barTypeEl ? barTypeEl.value : "20006"
    };

    const payload = {
      station_id: this.selectedBoStation,
      receipt_printer,
      kitchen_printers,
      bar_printer
    };

    try {
      const res = await fetch('/api/backoffice/printers', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (res.ok) {
        const resData = await res.json();
        this.showToast(`Impresoras guardadas en POS T (Estación ${resData.station_id || this.selectedBoStation})`);
      } else {
        this.showToast("Error al guardar impresoras", true);
      }
    } catch (e) {
      this.showToast("Error al guardar en POS T", true);
    }
  },

  async saveAndCloseBackOffice() {
    await this.saveBackOfficePrinters();
    this.goHome();
  },

  async testReceiptPrinter() {
    this.showToast("Enviando ticket de prueba a impresora de recibos...");
    try {
      const st = this.selectedBoStation ? `?station_id=${this.selectedBoStation}` : '';
      const res = await fetch(`/api/printers/test-receipt${st}`, { method: 'POST' });
      const data = await res.json();
      if (data.success) {
        this.showToast(`✅ Recibo impreso: ${data.printer_name}`);
      } else {
        this.showToast(`Error recibo: ${data.message || data.error}`, true);
      }
    } catch (e) {
      this.showToast("Error al enviar prueba de recibo", true);
    }
  },

  async testBackOfficePrinter() {
    this.showToast("Enviando ticket de prueba a cocina...");
    try {
      const res = await fetch('/api/printers/test', { method: 'POST' });
      const data = await res.json();
      const k = data.results?.kitchen || 'N/A';
      this.showToast(`Prueba Cocina: ${k}`);
    } catch (e) {
      this.showToast("Error al probar impresora", true);
    }
  },

  async testBackOfficeCurrent() {
    if (this.currentBoMainTab === 'receipt') {
      await this.testReceiptPrinter();
    } else if (this.currentBoMainTab === 'kitchen-bar') {
      await this.testBackOfficePrinter();
    } else {
      this.showToast("Pestaña informativa de POS T");
    }
  },

  // --- RECALL ORDERS SCREEN (CLON EXACTO ALDELO POS) ---
  async openRecallScreen() {
    this.recallSearchText = "";
    this.recallFilter = "all";
    const txtBox = document.getElementById('recall-search-txt');
    if (txtBox) txtBox.textContent = "";
    
    const modeBtn = document.getElementById('btn-recall-search-mode');
    if (modeBtn) {
      if (this.recallSearchMode === 'account') {
        modeBtn.textContent = 'Por número de cuenta';
        modeBtn.style.color = '#80d8ff';
        modeBtn.style.borderColor = '#0070ba';
      } else {
        modeBtn.textContent = 'Por #Orden';
        modeBtn.style.color = '#ffd54f';
        modeBtn.style.borderColor = '#ffb300';
      }
    }

    document.querySelectorAll('.recall-tab-btn').forEach(b => b.classList.remove('active'));
    const allTab = document.querySelector('.recall-tab-btn[data-filter="all"]');
    if (allTab) allTab.classList.add('active');

    await this.loadRecallOrders();
    this.showScreen('screen-recall');
  },

  closeRecallScreen() {
    this.toggleMobileRecallSearch(false);
    if (this.selectedTable) {
      this.showScreen('screen-tables');
    } else {
      this.showScreen('screen-home');
    }
  },

  toggleRecallSearchMode() {
    const btn = document.getElementById('btn-recall-search-mode');
    if (this.recallSearchMode === 'account') {
      this.recallSearchMode = 'order';
      if (btn) {
        btn.textContent = 'Por #Orden';
        btn.style.color = '#ffd54f';
        btn.style.borderColor = '#ffb300';
      }
    } else {
      this.recallSearchMode = 'account';
      if (btn) {
        btn.textContent = 'Por número de cuenta';
        btn.style.color = '#80d8ff';
        btn.style.borderColor = '#0070ba';
      }
    }
    if (!this.recallSearchText) {
      this.loadRecallOrders();
    }
  },

  scrollRecallDown() {
    const grid = document.getElementById('recall-cards-grid');
    if (grid) {
      grid.scrollBy({ top: 180, behavior: 'smooth' });
    }
  },

  async printOrderCheck(orderId) {
    try {
      this.showToast(`Imprimiendo cuenta #${orderId}...`);
      const res = await fetch(`/api/orders/${orderId}/print-check${this.getPrintCheckQuery()}`, { method: 'POST' });
      if (!res.ok) throw new Error("Error al imprimir cuenta");
      this.showToast(`Cuenta #${orderId} enviada a impresora`);
    } catch (e) {
      this.showToast(e.message, true);
    }
  },

  filterMyOrders() {
    if (!this.currentWaiter) {
      this.showToast("No hay mesero seleccionado", true);
      return;
    }
    const myName = (this.currentWaiter.name || this.currentWaiter.first_name || "").toLowerCase();
    const filtered = this.allRecallOrders.filter(o => o.waiter.toLowerCase().includes(myName));
    this.renderFilteredCards(filtered, `Mis ordenes (${this.currentWaiter.name || 'Oscar'})`);
  },

  async loadRecallOrders() {
    try {
      let url = `/api/recall-orders?type_filter=${this.recallFilter}&search_mode=${this.recallSearchMode}`;
      if (this.recallSearchText) {
        url += `&search=${encodeURIComponent(this.recallSearchText)}`;
      }
      const res = await fetch(url);
      this.allRecallOrders = await res.json();
      this.renderRecallOrders();
    } catch (e) {
      this.showToast("Error cargando órdenes", true);
    }
  },

  filterRecallType(typeId, btnEl) {
    this.recallFilter = typeId;
    document.querySelectorAll('.recall-tab-btn').forEach(b => b.classList.remove('active'));
    if (btnEl) {
      btnEl.classList.add('active');
    } else {
      const target = document.querySelector(`.recall-tab-btn[data-filter="${typeId}"]`);
      if (target) target.classList.add('active');
    }
    this.loadRecallOrders();
  },

  renderRecallOrders() {
    const banner = document.getElementById('recall-orders-banner');
    if (banner) {
      if (this.recallSearchText) {
        const modeLabel = (this.recallSearchMode === 'order') ? 'Por #Orden' : 'Por Cuenta/Mesa';
        banner.textContent = `Búsqueda: "${this.recallSearchText}" (${modeLabel})`;
      } else {
        const titles = {
          'all': 'Ordenes abiertas',
          '1': 'Mesas abiertas',
          '2': 'Para Llevar - Ordenes abiertas',
          '3': 'Drive-In - Ordenes abiertas',
          '4': 'Domicilio - Ordenes abiertas',
          '5': 'Bar - Ordenes abiertas'
        };
        banner.textContent = titles[this.recallFilter] || 'Ordenes abiertas';
      }
    }
    this.renderFilteredCards(this.allRecallOrders);
  },

  renderFilteredCards(ordersList, bannerOverride) {
    const grid = document.getElementById('recall-cards-grid');
    if (!grid) return;
    grid.innerHTML = "";

    if (bannerOverride) {
      const banner = document.getElementById('recall-orders-banner');
      if (banner) banner.textContent = bannerOverride;
    }

    const countNum = document.getElementById('recall-count-num');
    if (countNum) {
      countNum.textContent = ordersList.length;
    }

    if (ordersList.length === 0) {
      const msg = this.recallSearchText 
        ? `No se encontraron órdenes con la búsqueda "${this.recallSearchText}".` 
        : `No se encontraron órdenes abiertas.`;
      grid.innerHTML = `<div style="grid-column: 1 / -1; text-align: center; color: #888; padding: 40px; font-size: 15px;">${msg}</div>`;
      return;
    }

    ordersList.forEach(ord => {
      const card = document.createElement('div');
      card.className = 'recall-order-card';
      if (ord.is_paid) {
        card.style.borderColor = '#00c853';
      }
      const acctNum = ord.account_number || 1;
      const formattedAmt = ord.amount.toFixed(2).replace('.', ',');
      const paidBadge = ord.is_paid 
        ? `<span style="background: rgba(0,230,118,0.2); color: #00e676; border: 1px solid #00e676; border-radius: 4px; padding: 1px 5px; font-size: 10px; font-weight: bold; margin-left: 4px;">PAGADA</span>` 
        : '';
      card.innerHTML = `
        <div class="recall-card-info-wrap">
          <div class="recall-card-row-top">
            <span style="font-size: 15px; font-weight: 900;"><strong style="color: #ffffff;">O#${ord.order_id}</strong> ${paidBadge}</span>
            <span style="font-size: 13px; font-weight: 700; opacity: 0.95;">${ord.order_type}${ord.table ? ' • ' + ord.table : ''}</span>
            <span style="color: #ffffff; font-weight: 900; font-size: 15px;">T#${acctNum}</span>
          </div>
          <div class="recall-card-row-mid">${ord.elapsed}</div>
          <div class="recall-card-row-bot">
            <span style="max-width: 130px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">${ord.waiter}</span>
            <span style="color: #ffffff; font-weight: 900; font-size: 14.5px;">$${formattedAmt}</span>
            <span style="font-size: 11.5px; opacity: 0.9;">${ord.time}</span>
          </div>
        </div>
        <button class="recall-card-print-btn" onclick="event.stopPropagation(); app.printOrderCheck(${ord.order_id})" title="Imprimir cuenta">
          <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="#00e5ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="6 9 6 2 18 2 18 9"></polyline>
            <path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"></path>
            <rect x="6" y="14" width="12" height="8"></rect>
          </svg>
        </button>
      `;
      card.onclick = () => this.openOrderRevisada(ord.order_id);
      grid.appendChild(card);
    });
  },

  async openOrderRevisada(orderId) {
    try {
      const res = await fetch(`/api/orders/${orderId}`);
      if (!res.ok) throw new Error("No se pudo cargar la orden");
      const order = await res.json();
      this.currentRevisadaOrder = order;

      // Actualizar cabecera del ticket
      const srvName = order.waiter_name || (this.currentWaiter ? this.currentWaiter.name : "Oscar");
      document.getElementById('rev-waiter-name').textContent = `Mesero: ${srvName}`;
      
      const acctNum = order.account_number || 1;
      const statusSuffix = order.is_paid ? ' (PAGADA)' : (order.status_code === '3' ? ' (ANULADA)' : '');
      const orderIdEl = document.getElementById('rev-order-id-txt');
      if (orderIdEl) {
        orderIdEl.textContent = `# de Orden: ${order.order_id}${statusSuffix}`;
        orderIdEl.style.color = order.is_paid ? '#00e676' : '';
      }
      document.getElementById('rev-order-type-txt').textContent = order.order_type || "Mesas";
      document.getElementById('rev-table-name-txt').textContent = `Mesa: ${order.table_text || order.table_id}`;
      document.getElementById('rev-guests-txt').textContent = `Personas: ${order.guests || 1}`;
      const revCustRow = document.getElementById('rev-customer-row');
      const revCustTxt = document.getElementById('rev-customer-name-txt');
      if (revCustRow && revCustTxt) {
        if (order.customer_name) {
          revCustTxt.textContent = `Cliente: ${order.customer_name}`;
          revCustRow.style.display = 'flex';
        } else {
          revCustTxt.textContent = '';
          revCustRow.style.display = 'none';
        }
      }

      // Renderizar platos del ticket
      const listEl = document.getElementById('rev-ticket-items-list');
      listEl.innerHTML = "";
      if (!order.items || order.items.length === 0) {
        listEl.innerHTML = `<div style="text-align: center; color: #888; padding: 20px;">Sin platos registrados</div>`;
      } else {
        order.items.forEach(it => {
          const isCancelled = (it.cancelled === true);
          const itemRow = document.createElement('div');
          itemRow.className = isCancelled ? 'rev-item-line rev-item-cancelled' : 'rev-item-line';
          if (isCancelled) {
            itemRow.style.textDecoration = 'line-through';
            itemRow.style.opacity = '0.55';
            itemRow.style.color = '#ff6b6b';
          }
          const rawTotal = (it.total !== undefined && it.total !== null)
            ? Number(it.total)
            : (Number(it.unit_price || 0) * Number(it.quantity || 1));
          const itemPrice = rawTotal.toFixed(2).replace('.', ',');
          const cancelBadge = isCancelled ? ' (ANULADO)' : '';
          itemRow.innerHTML = `
            <span>${it.quantity} *${it.name}${cancelBadge}</span>
            <span>${itemPrice}</span>
          `;
          listEl.appendChild(itemRow);

          if (it.modifiers && it.modifiers.length > 0) {
            it.modifiers.forEach(m => {
              const modRow = document.createElement('div');
              modRow.className = 'rev-mod-line';
              if (isCancelled) {
                modRow.style.textDecoration = 'line-through';
                modRow.style.opacity = '0.5';
              }
              const mName = m.name || m;
              const mCost = Number(m.cost || 0);
              modRow.textContent = mCost > 0 ? `${mName} (+$${mCost.toFixed(2).replace('.', ',')})` : mName;
              listEl.appendChild(modRow);
            });
          }
        });
      }

      // Pie de ticket idéntico a Aldelo Foto usuario: >> # de cuenta:   X <<
      const accSuffix = order.is_paid ? ' (PAGADA)' : '';
      document.getElementById('rev-account-num-txt').textContent = `>> # de cuenta:   ${acctNum}${accSuffix} <<`;
      document.getElementById('rev-datetime-txt').textContent = order.order_datetime || "";

      // Totales
      const sub = (order.subtotal || 0).toFixed(2).replace('.', ',');
      const tx = (order.tax || 0).toFixed(2).replace('.', ',');
      const tot = (order.total || 0).toFixed(2).replace('.', ',');
      document.getElementById('rev-subtotal-val').textContent = sub;
      document.getElementById('rev-tax-val').textContent = tx;
      document.getElementById('rev-total-due-val').textContent = `$${tot}`;

      this.showScreen('screen-order-revisada');
    } catch (e) {
      this.showToast(e.message, true);
    }
  },

  editOrderFromRevisada() {
    if (this.currentRevisadaOrder) {
      if (this.currentRevisadaOrder.is_paid || this.currentRevisadaOrder.status_code === '2') {
        this.showToast("Esta orden ya fue pagada y está cerrada", true);
        return;
      }
      this.openExistingOrder(this.currentRevisadaOrder.order_id);
    }
  },

  async printCurrentOrderFromRevisada() {
    if (!this.currentRevisadaOrder) return;
    await this.printOrderCheck(this.currentRevisadaOrder.order_id);
  },

  rushCurrentOrder() {
    if (!this.currentRevisadaOrder) return;
    if (this.currentRevisadaOrder.is_paid || this.currentRevisadaOrder.status_code === '2') {
      this.showToast("Esta orden ya está pagada y finalizada", true);
      return;
    }
    this.showToast(`Orden #${this.currentRevisadaOrder.order_id} marcada como Apresurada (RUSH)`);
  },

  scrollRevTicket(delta) {
    const listEl = document.getElementById('rev-ticket-items-list');
    if (listEl) {
      listEl.scrollBy({ top: delta, behavior: 'smooth' });
    }
  },

  recallTypeDigit(digit) {
    if (this.recallSearchText.length < 10) {
      this.recallSearchText += digit;
      const txt = document.getElementById('recall-search-txt');
      if (txt) txt.textContent = this.recallSearchText;
      // No realizar búsqueda automática mientras escribe, solo al presionar 'Buscar'
    }
  },

  recallBackspace() {
    if (this.recallSearchText.length > 0) {
      this.recallSearchText = this.recallSearchText.slice(0, -1);
      const txt = document.getElementById('recall-search-txt');
      if (txt) txt.textContent = this.recallSearchText;
    }
  },

  recallClearSearch() {
    this.recallSearchText = "";
    const txt = document.getElementById('recall-search-txt');
    if (txt) txt.textContent = "";
    this.loadRecallOrders();
  },

  async recallSearchSubmit() {
    this.toggleMobileRecallSearch(false);
    if (!this.recallSearchText) {
      await this.loadRecallOrders();
      return;
    }

    try {
      let url = `/api/recall-orders?type_filter=${this.recallFilter}&search_mode=${this.recallSearchMode}&search=${encodeURIComponent(this.recallSearchText)}`;
      const res = await fetch(url);
      const orders = await res.json();
      this.allRecallOrders = orders;
      this.renderRecallOrders();

      if (orders.length === 0) {
        this.showToast(`No se encontró la orden #${this.recallSearchText}`, true);
        return;
      }

      // Si hay coincidencia exacta con el número de orden o si solo hay 1 resultado, abrir directamente la orden
      const exactMatch = orders.find(o => String(o.order_id) === String(this.recallSearchText).trim());
      if (exactMatch) {
        await this.openOrderRevisada(exactMatch.order_id);
      } else if (orders.length === 1) {
        await this.openOrderRevisada(orders[0].order_id);
      }
    } catch (e) {
      this.showToast("Error al buscar orden", true);
    }
  },

  async openExistingOrder(orderId) {
    try {
      const res = await fetch(`/api/orders/${orderId}`);
      if (!res.ok) throw new Error("No se pudo cargar la orden");
      const order = await res.json();

      this.currentOrderId = orderId;
      this.currentAccountNumber = order.account_number || 1;
      if (order.tax_rate) this.taxRate = parseFloat(order.tax_rate);
      this.selectedTicketItemIndex = -1;

      if (!this.currentWaiter) {
        this.currentWaiter = { id: order.waiter_id, name: order.waiter_name, first_name: order.waiter_name };
      }

      this.selectedTable = { id: order.table_id, number: order.table_text || order.table_id, is_occupied: true };
      this.guestCount = order.guests || 1;
      this.customerName = order.customer_name || "";
      if (order.discount_used && Number(order.discount_used) > 0) {
        this.orderDiscount = {
          id: order.discount_id || null,
          name: 'Descuento',
          amount: (order.discount_basis === '1' && Number(order.discount_amount) > 0)
            ? Number(order.discount_amount)
            : Number(order.discount_used),
          basis: order.discount_basis === '1' ? '1' : '2'
        };
      } else {
        this.orderDiscount = null;
      }
      this.cashDiscountAmount = Number(order.cash_discount || 0);
      this.resetDraftOrder();
      this.orderItems = (order.items || []).map(it => ({
        ...it,
        is_existing: true,
        discount_label: (it.discount_used && Number(it.discount_used) > 0) ? (it.discount_label || 'Descuento') : it.discount_label
      }));

      // Update header elements matching Aldelo Foto 2
      const acctNum = order.account_number || 1;
      const srvEl = document.getElementById('ticket-server-title');
      if (srvEl) srvEl.textContent = `Mesero: ${order.waiter_name}`;
      const ordEl = document.getElementById('ticket-order-num-title');
      if (ordEl) ordEl.textContent = `# de Orden: ${orderId}`;
      const tblEl = document.getElementById('ticket-table-title');
      if (tblEl) tblEl.textContent = `Mesa: ${this.selectedTable.number}`;
      const gstEl = document.getElementById('ticket-guests-title');
      if (gstEl) gstEl.textContent = `Personas: ${this.guestCount}`;
      const timeEl = document.getElementById('ticket-time-now');
      if (timeEl) timeEl.textContent = order.order_datetime || '';

      document.getElementById('order-screen-table-status').textContent = `Mesa ${this.selectedTable.number} (Cuenta #${acctNum} • Orden #${orderId})`;

      this.updateCustomerNameDisplay();
      this.updateTicket();
      this.setMobileOrderTab('menu');
      await this.loadMenuGroups();
      await this.loadMenuItems(this.activeMenuGroupId);
      this.showScreen('screen-order');
    } catch (e) {
      this.showToast(e.message, true);
    }
  },

  // --- TABLES SELECTION ---
  async loadTableGroups() {
    const res = await fetch('/api/table-groups');
    this.tableGroups = await res.json();
    const container = document.getElementById('room-tabs-container');
    container.innerHTML = "";
    this.tableGroups.forEach(g => {
      const btn = document.createElement('button');
      btn.className = `room-tab-btn ${g.id === this.activeGroupId ? 'active' : ''}`;
      btn.textContent = g.name;
      btn.onclick = () => {
        this.activeGroupId = g.id;
        document.querySelectorAll('.room-tab-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        this.renderTables();
      };
      container.appendChild(btn);
    });
  },

  async loadTables() {
    const res = await fetch('/api/tables');
    this.allTables = await res.json();
    this.renderTables();
  },

  renderTables() {
    const canvas = document.getElementById('tables-canvas');
    canvas.innerHTML = "";

    const filtered = this.allTables.filter(t => t.group_id === this.activeGroupId);

    filtered.forEach(t => {
      const box = document.createElement('div');
      box.className = `table-box ${t.is_occupied ? 'occupied' : ''}`;
      
      if (t.grid_row !== undefined && t.grid_col !== undefined) {
        box.style.gridColumnStart = t.grid_col + 1;
        box.style.gridRowStart = t.grid_row + 1;
      }

      const totalStr = (t.active_order && t.active_order.total) ? '$' + t.active_order.total.toFixed(2) : '$0.00';
      const orderCountBadge = (t.order_count && t.order_count > 1) ? ` (${t.order_count})` : '';

      box.innerHTML = `
        <div class="table-number">${t.number}</div>
        <div class="table-meta">${t.is_occupied ? totalStr + orderCountBadge : 'Libre'}</div>
      `;

      box.onclick = () => this.onSelectTable(t);
      canvas.appendChild(box);
    });
  },

  trackGuestNumber: true,
  isTransferringTable: false,

  openOrderInfoModal() {
    document.getElementById('modal-order-info').classList.add('active');
  },

  closeOrderInfoModal() {
    document.getElementById('modal-order-info').classList.remove('active');
  },

  async startTableTransfer() {
    this.closeOrderInfoModal();
    this.isTransferringTable = true;
    const ttl = document.getElementById('tables-screen-title');
    if (ttl) ttl.textContent = 'Seleccione la nueva mesa para pasar la orden';
    await this.loadTables();
    this.showScreen('screen-tables');
  },

  async changeOrderType(typeCode, typeLabel) {
    this.closeOrderInfoModal();
    if (this.currentOrderId) {
      try {
        const res = await fetch(`/api/orders/${this.currentOrderId}/transfer-table`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ table_id: 0, order_type: typeCode })
        });
        if (!res.ok) throw new Error("No se pudo cambiar el tipo de orden");
        this.showToast(`Orden #${this.currentOrderId} cambiada a ${typeLabel}`);
        const tblEl = document.getElementById('ticket-table-title');
        if (tblEl) tblEl.textContent = `Tipo: ${typeLabel}`;
        const stEl = document.getElementById('order-screen-table-status');
        if (stEl) stEl.textContent = `${typeLabel} (Orden #${this.currentOrderId})`;
      } catch (e) {
        this.showToast(e.message, true);
      }
    } else {
      this.showToast(`Tipo seleccionado: ${typeLabel}`);
    }
  },

  async onSelectTable(table) {
    // Modo traslado de orden a otra mesa
    if (this.isTransferringTable) {
      this.isTransferringTable = false;
      const ttl = document.getElementById('tables-screen-title');
      if (ttl) ttl.textContent = 'Seleccione Número de Mesa';

      const targetNum = table.number || table.id;
      if (this.currentOrderId) {
        try {
          const res = await fetch(`/api/orders/${this.currentOrderId}/transfer-table`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ table_id: table.id, order_type: '1' })
          });
          if (!res.ok) {
            const err = await res.json();
            throw new Error(err.detail || "Error al pasar la orden de mesa");
          }
          this.selectedTable = { id: table.id, number: targetNum, is_occupied: true };
          const tblEl = document.getElementById('ticket-table-title');
          if (tblEl) tblEl.textContent = `Mesa: ${targetNum}`;
          const stEl = document.getElementById('order-screen-table-status');
          if (stEl) stEl.textContent = `Mesa ${targetNum} (Cuenta #${this.currentAccountNumber || 1} • Orden #${this.currentOrderId})`;
          this.showScreen('screen-order');
          this.showToast(`Orden #${this.currentOrderId} pasada a Mesa ${targetNum}`);
        } catch (e) {
          this.showToast(e.message, true);
          this.showScreen('screen-order');
        }
      } else {
        this.selectedTable = { id: table.id, number: targetNum, is_occupied: table.is_occupied };
        const tblEl = document.getElementById('ticket-table-title');
        if (tblEl) tblEl.textContent = `Mesa: ${targetNum}`;
        const stEl = document.getElementById('order-screen-table-status');
        if (stEl) stEl.textContent = `Mesa ${targetNum}`;
        this.showScreen('screen-order');
        this.showToast(`Mesa cambiada a ${targetNum}`);
      }
      return;
    }

    this.selectedTable = table;
    if (table.is_occupied) {
      this.openTableChecks(table.id);
    } else if (!this.trackGuestNumber) {
      this.isEditingExistingOrderGuests = false;
      this.guestCount = 1;
      this.openOrderScreen();
    } else {
      this.isEditingExistingOrderGuests = false;
      this.guestCount = 4;
      document.getElementById('guests-display').textContent = String(this.guestCount);
      const backBtn = document.getElementById('btn-guests-back');
      if (backBtn) backBtn.textContent = 'Volver a Mesas';
      this.showScreen('screen-guests');
    }
  },

  // --- CHEQUES DE MESA (FOTO 1) ---
  async openTableChecks(tableId) {
    try {
      const res = await fetch(`/api/tables/${tableId}/checks`);
      if (!res.ok) throw new Error("No se pudieron cargar los cheques de la mesa");
      const data = await res.json();
      this.tableChecksData = data;
      this.selectedCheckIndex = 0;

      const titleEl = document.getElementById('checks-table-label');
      if (titleEl) titleEl.textContent = `Mesa ${data.table_number}`;

      this.renderTableChecks();
      this.showScreen('screen-table-checks');
    } catch (e) {
      this.showToast(e.message, true);
    }
  },

  renderTableChecks() {
    const container = document.getElementById('checks-cards-container');
    if (!container) return;
    container.innerHTML = "";

    const checks = (this.tableChecksData && this.tableChecksData.checks) ? this.tableChecksData.checks : [];
    if (checks.length === 0) {
      container.innerHTML = `
        <div style="color: #fff; font-size: 20px; margin: auto; text-align: center;">
          No hay órdenes activas en esta mesa
          <div style="margin-top: 18px;">
            <button class="chk-action-btn" onclick="app.newCheckOnTable()" style="background: #00c853; padding: 12px 24px; font-size: 16px; border-radius: 8px;">
              Crear Nueva Orden
            </button>
          </div>
        </div>`;
      return;
    }

    checks.forEach((chk, idx) => {
      const isSelected = (idx === this.selectedCheckIndex);
      const card = document.createElement('div');
      card.className = `chk-card ${isSelected ? 'active' : ''}`;
      card.onclick = () => this.selectCheck(idx);
      card.ondblclick = () => this.editSelectedCheck();

      const itemsHtml = (chk.items || []).map(it => {
        const isCanc = (it.cancelled === true);
        const qty = parseInt(it.quantity) || 1;
        const name = it.name || "Plato";
        const unitP = parseFloat(it.unit_price) || 0.0;
        const price = (unitP * qty).toFixed(2).replace('.', ',');
        return `
          <div class="chk-receipt-line" style="${isCanc ? 'color: red; text-decoration: line-through;' : ''}">
            <span>${qty} *${name}</span>
            <span>${isCanc ? '0,00' : price}</span>
          </div>
          ${(it.modifiers || []).map(m => `
            <div class="chk-receipt-mod">
              ${m.name} 0,00Cada uno
            </div>
          `).join('')}
        `;
      }).join('');

      const subtotalVal = (parseFloat(chk.subtotal) || 0.0).toFixed(2).replace('.', ',');
      const taxVal = (parseFloat(chk.tax) || 0.0).toFixed(2).replace('.', ',');
      const totalVal = (parseFloat(chk.total) || 0.0).toFixed(2).replace('.', ',');
      const checkPos = idx + 1;
      const totalTableChecks = checks.length;
      const acctNum = chk.account_number || checkPos;
      const stDisplay = chk.station_id || this.activeStationId || 5;

      card.innerHTML = `
        <div class="chk-card-header"># de Cheque: ${checkPos}/${totalTableChecks}</div>
        <div class="chk-receipt-body" id="chk-receipt-body-${idx}">
          <div class="chk-receipt-header-meta">
            <div class="chk-meta-row">
              <span>Mesero: ${chk.waiter_name || 'Oscar'}</span>
              <span>Estación: ${stDisplay}</span>
            </div>
            <div style="border-bottom: 1px dashed #000; margin: 4px 0;"></div>
            <div class="chk-meta-row">
              <span style="font-weight: 900; color: #000;"># de Orden: ${chk.order_id}</span>
              <span>Mesas</span>
            </div>
            <div class="chk-meta-row">
              <span>Mesa: ${chk.table_text || (this.tableChecksData ? this.tableChecksData.table_number : '')}</span>
              <span>Personas: ${chk.guests || 1}</span>
            </div>
            ${chk.customer_name ? `<div class="chk-meta-row" style="font-weight:900;"><span>Cliente: ${chk.customer_name}</span></div>` : ''}
          </div>

          <div class="chk-receipt-items">
            ${itemsHtml}
          </div>

          <div class="chk-receipt-footer-meta">
            <div style="font-weight: 900; font-size: 14px;">&gt;&gt; # de cuenta:   ${acctNum} &lt;&lt;</div>
            <div style="margin-top: 3px; font-weight: normal;">${chk.order_datetime || ''}</div>
          </div>

          <div class="chk-scroll-nav">
            <button class="chk-scroll-btn" onclick="event.stopPropagation(); app.scrollCheckReceipt(${idx}, -70)">▲</button>
            <button class="chk-scroll-btn" onclick="event.stopPropagation(); app.scrollCheckReceipt(${idx}, 70)">▼</button>
          </div>
        </div>

        <div class="chk-card-totals">
          <div class="chk-tot-col">
            <span class="chk-tot-label">Subtotal</span>
            <span class="chk-tot-val">${subtotalVal}</span>
          </div>
          <div class="chk-tot-col">
            <span class="chk-tot-label">Impuesto</span>
            <span class="chk-tot-val">${taxVal}</span>
          </div>
          <div class="chk-tot-col" style="align-items: flex-end;">
            <span class="chk-tot-label" style="color: #ff5252;">Total debido</span>
            <span class="chk-tot-val due">$${totalVal}</span>
          </div>
        </div>
      `;

      container.appendChild(card);
    });
  },

  selectCheck(index) {
    this.selectedCheckIndex = index;
    const cards = document.querySelectorAll('.chk-card');
    cards.forEach((c, idx) => {
      if (idx === index) {
        c.classList.add('active');
        c.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'nearest' });
      } else {
        c.classList.remove('active');
      }
    });
  },

  editSelectedCheck() {
    if (!this.tableChecksData || !this.tableChecksData.checks || !this.tableChecksData.checks[this.selectedCheckIndex]) {
      this.showToast("Seleccione un cheque primero", true);
      return;
    }
    const chk = this.tableChecksData.checks[this.selectedCheckIndex];
    this.openExistingOrder(chk.order_id);
  },

  newCheckOnTable() {
    if (!this.selectedTable) return;
    this.currentOrderId = null;
    this.orderItems = [];
    this.guestCount = 1;
    this.selectedTicketItemIndex = -1;
    this.openOrderScreen();
  },

  async printSelectedCheck() {
    if (!this.tableChecksData || !this.tableChecksData.checks || !this.tableChecksData.checks[this.selectedCheckIndex]) {
      this.showToast("Seleccione un cheque para imprimir", true);
      return;
    }
    const chk = this.tableChecksData.checks[this.selectedCheckIndex];
    this.showToast(`🖨️ Imprimiendo Cheque #${chk.check_label} (Orden #${chk.order_id})...`);
    try {
      const res = await fetch(`/api/orders/${chk.order_id}/print-check${this.getPrintCheckQuery()}`, { method: 'POST' });
      const data = await res.json();
      if (data.success) {
        this.showToast(`✅ Cheque #${chk.order_id} impreso con éxito`);
      } else {
        this.showToast(`⚠️ No se pudo enviar a impresora`);
      }
    } catch (e) {
      this.showToast(`Error de impresión: ${e.message}`, true);
    }
  },

  async printAllChecksOnTable() {
    if (!this.selectedTable) return;
    this.showToast(`🖨️ Imprimiendo todos los cheques de la Mesa ${this.selectedTable.number}...`);
    try {
      const res = await fetch(`/api/tables/${this.selectedTable.id}/print-all-checks${this.getPrintCheckQuery()}`, { method: 'POST' });
      const data = await res.json();
      this.showToast(`✅ Se imprimieron ${data.count || 0} cheques de la Mesa`);
    } catch (e) {
      this.showToast(`Error de impresión: ${e.message}`, true);
    }
  },

  scrollCheckReceipt(index, delta) {
    const el = document.getElementById(`chk-receipt-body-${index}`);
    if (el) el.scrollTop += delta;
  },

  scrollTicket(delta) {
    const el = document.getElementById('ticket-items-list');
    if (el) el.scrollTop += delta;
  },

  // --- GUEST COUNT ---
  isEditingExistingOrderGuests: false,

  guestPress(digit) {
    const el = document.getElementById('guests-display');
    let str = (el.textContent || "").trim();
    if (str.length < 2) {
      str = (str === "0" ? "" : str) + digit;
      el.textContent = str;
    }
  },

  guestBackspace() {
    const el = document.getElementById('guests-display');
    let str = (el.textContent || "").trim();
    if (str.length > 0) {
      el.textContent = str.slice(0, -1);
    }
  },

  guestClear() {
    document.getElementById('guests-display').textContent = "";
  },

  cancelGuests() {
    if (this.isEditingExistingOrderGuests) {
      this.isEditingExistingOrderGuests = false;
      this.showScreen('screen-order');
    } else {
      this.showScreen('screen-tables');
    }
  },

  confirmGuests() {
    const raw = (document.getElementById('guests-display').textContent || "").trim();
    const val = parseInt(raw, 10);
    if (!val || val < 1) {
      this.showToast("Ingrese un número válido de personas", true);
      return;
    }
    this.guestCount = val;
    if (this.isEditingExistingOrderGuests) {
      this.isEditingExistingOrderGuests = false;
      const gstEl = document.getElementById('ticket-guests-title');
      if (gstEl) gstEl.textContent = `Personas: ${this.guestCount}`;
      this.showScreen('screen-order');
      this.showToast(`Personas actualizadas a ${this.guestCount}`);
    } else {
      this.openOrderScreen();
    }
  },

  // --- ORDER ENTRY & MENU ---
  async openOrderScreen() {
    this.orderItems = [];
    this.currentOrderId = null;
    this.customerName = "";
    this.orderDiscount = null;
    this.cashDiscountAmount = 0;
    this.selectedTicketItemIndex = -1;
    this.setPendingQuantity(1);
    this.updateCustomerNameDisplay();

    const srvName = this.currentWaiter ? this.currentWaiter.name : "Oscar";
    const srvEl = document.getElementById('ticket-server-title');
    if (srvEl) srvEl.textContent = `Mesero: ${srvName}`;
    const ordEl = document.getElementById('ticket-order-num-title');
    if (ordEl) ordEl.textContent = `# de Orden: (Nueva)`;
    const tblEl = document.getElementById('ticket-table-title');
    if (tblEl) tblEl.textContent = `Mesa: ${this.selectedTable.number}`;
    const gstEl = document.getElementById('ticket-guests-title');
    if (gstEl) gstEl.textContent = `Personas: ${this.guestCount}`;
    const timeEl = document.getElementById('ticket-time-now');
    if (timeEl) {
      const now = new Date();
      timeEl.textContent = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    }

    this.updateTicket();
    this.setMobileOrderTab('menu');
    document.getElementById('order-screen-table-status').textContent = `Mesa ${this.selectedTable.number}`;

    await this.loadMenuGroups();
    await this.loadMenuItems(this.activeMenuGroupId);
    this.showScreen('screen-order');
  },

  getContrastTextColor(hexColor) {
    if (!hexColor || typeof hexColor !== 'string') return '#ffffff';
    let hex = hexColor.trim().replace('#', '');
    if (hex.length === 3) {
      hex = hex.split('').map(c => c + c).join('');
    }
    if (hex.length !== 6) return '#ffffff';
    const r = parseInt(hex.slice(0, 2), 16);
    const g = parseInt(hex.slice(2, 4), 16);
    const b = parseInt(hex.slice(4, 6), 16);
    if (isNaN(r) || isNaN(g) || isNaN(b)) return '#ffffff';
    const lum = (0.299 * r + 0.587 * g + 0.114 * b);
    return lum >= 145 ? '#111111' : '#ffffff';
  },

  async loadMenuGroups() {
    try {
      const res = await fetch('/api/menu/groups');
      this.menuGroups = await res.json();
    } catch (e) {
      console.warn("Could not load menu groups", e);
    }
    const panel = document.getElementById('categories-panel');
    if (!panel) return;
    panel.innerHTML = "";

    const isPhoneMode = window.innerWidth < 550;

    // Asegurar que haya un grupo activo válido
    if (!this.activeMenuGroupId || !this.menuGroups.some(g => g.id === this.activeMenuGroupId)) {
      if (this.menuGroups.length > 0) {
        this.activeMenuGroupId = this.menuGroups[0].id;
      }
    }

    this.menuGroups.forEach((g, idx) => {
      const btn = document.createElement('button');
      const isActive = (g.id === this.activeMenuGroupId);
      btn.className = `cat-btn ${isActive ? 'active' : ''}`;
      
      // Cuadrícula exacta de Aldelo: 2 columnas
      // Col 1: idx par (0, 2, 4...)
      // Col 2: idx impar (1, 3, 5...)
      // Fila: Math.floor(idx / 2) + 1
      if (!isPhoneMode) {
        const catRow = Math.floor(idx / 2) + 1;
        const catCol = (idx % 2 === 0) ? 1 : 2;
        btn.style.gridRowStart = catRow;
        btn.style.gridColumnStart = catCol;
      } else {
        btn.style.gridRowStart = 'auto';
        btn.style.gridColumnStart = 'auto';
      }

      // Color oficial de Aldelo:
      // Todas las categorías estándar son Azul Oficial (#0080ff).
      // Solo promociones o domicilios usan colores específicos (Rojo #ff0000, Rosa #ff8080).
      let catColor = '#0080ff';
      if (g.color && g.color.toLowerCase() !== '#fde1aa' && g.color !== 'transparent') {
        catColor = g.color;
      }
      const catTextColor = this.getContrastTextColor(catColor);
      btn.dataset.color = catColor;
      btn.dataset.textColor = catTextColor;
      if (!isActive) {
        btn.style.backgroundColor = catColor;
        btn.style.color = catTextColor;
        btn.style.textShadow = (catTextColor === '#111111') ? 'none' : '';
      }
  
      btn.innerHTML = `
        ${g.image ? `<img src="${g.image}" alt="" onerror="this.remove()">` : ''}
        <span style="color: inherit;">${g.name}</span>
      `;
      btn.onclick = () => {
        this.activeMenuGroupId = g.id;
        document.querySelectorAll('.cat-btn').forEach(b => {
          b.classList.remove('active');
          b.style.backgroundColor = b.dataset.color || '#0080ff';
          const tc = b.dataset.textColor || '#ffffff';
          b.style.color = tc;
          b.style.textShadow = (tc === '#111111') ? 'none' : '';
        });
        btn.classList.add('active');
        btn.style.backgroundColor = ''; // Aplica el verde brillante oficial .cat-btn.active
        btn.style.color = '#ffffff';
        btn.style.textShadow = '';
        this.loadMenuItems(g.id);
      };
      panel.appendChild(btn);
    });

    // Botón de navegación / scroll hacia abajo en Aldelo si hay más de 18 categorías
    if (!isPhoneMode && this.menuGroups.length > 18) {
      const navBtn = document.createElement('button');
      navBtn.className = 'cat-nav-btn';
      navBtn.innerHTML = '▼';
      navBtn.title = 'Ver más categorías';
      navBtn.style.gridColumn = '1 / span 2';
      navBtn.style.gridRowStart = Math.ceil(this.menuGroups.length / 2) + 1;
      navBtn.style.height = '34px';
      navBtn.style.background = '#1a2738';
      navBtn.style.color = '#ffffff';
      navBtn.style.border = '1px solid #334e68';
      navBtn.style.borderRadius = '4px';
      navBtn.style.fontSize = '14px';
      navBtn.style.fontWeight = 'bold';
      navBtn.style.cursor = 'pointer';
      navBtn.onclick = () => {
        if (panel.scrollTop + panel.clientHeight >= panel.scrollHeight - 10) {
          panel.scrollTo({ top: 0, behavior: 'smooth' });
          navBtn.innerHTML = '▼';
        } else {
          panel.scrollBy({ top: 180, behavior: 'smooth' });
          setTimeout(() => {
            if (panel.scrollTop + panel.clientHeight >= panel.scrollHeight - 10) {
              navBtn.innerHTML = '▲';
            }
          }, 200);
        }
      };
      panel.appendChild(navBtn);
    }
  },

  async loadMenuItems(groupId) {
    this.activeMenuGroupId = groupId;
    const res = await fetch(`/api/menu/items?group_id=${groupId}`);
    this.currentMenuItems = await res.json();
    const panel = document.getElementById('products-panel');
    panel.innerHTML = "";

    const isPhoneMode = (window.innerWidth < 550);

    if (isPhoneMode) {
      // MODO CELULAR ESTRECHO (< 550px): Flujo adaptativo
      panel.className = 'products-panel portrait-flow';

      this.currentMenuItems.forEach(item => {
        const card = document.createElement('div');
        card.className = 'product-card';
        if (item.button_color && item.button_color !== '#e7e7d4' && item.button_color !== '#ffffff') {
          card.style.backgroundColor = item.button_color;
          const txtColor = this.getContrastTextColor(item.button_color);
          card.style.color = txtColor;
          card.style.textShadow = (txtColor === '#111111') ? 'none' : '';
        }
        card.innerHTML = `
          ${item.image ? `<img src="${item.image}" alt="${item.name}" onerror="this.style.display='none'">` : ''}
          <div class="product-name">${item.name}</div>
        `;
        if (card.style.color) {
          const pName = card.querySelector('.product-name');
          if (pName) pName.style.color = card.style.color;
        }
        card.onclick = () => this.addItemToOrder(item);
        panel.appendChild(card);
      });
    } else {
      // TABLETS (VERTICAL Y HORIZONTAL) Y COMPUTADORAS:
      // Cuadrícula exacta de 4 columnas oficiales de Aldelo POS para preservar la memoria muscular
      panel.className = 'products-panel pos-fixed-grid';

      this.currentMenuItems.forEach(item => {
        const card = document.createElement('div');
        card.className = 'product-card';

        // 1-based indexing para CSS grid
        if (item.grid_row !== undefined && item.grid_row >= 0 && item.grid_col !== undefined && item.grid_col >= 0) {
          card.style.gridRowStart = item.grid_row + 1;
          card.style.gridColumnStart = item.grid_col + 1;
        }

        // Color de botón exacto de la base de datos de Aldelo
        if (item.button_color && item.button_color !== '#e7e7d4' && item.button_color !== '#ffffff') {
          card.style.backgroundColor = item.button_color;
          const txtColor = this.getContrastTextColor(item.button_color);
          card.style.color = txtColor;
          card.style.textShadow = (txtColor === '#111111') ? 'none' : '';
        }

        card.innerHTML = `
          ${item.image ? `<img src="${item.image}" alt="${item.name}" onerror="this.style.display='none'">` : ''}
          <div class="product-name">${item.name}</div>
        `;
        if (card.style.color) {
          const pName = card.querySelector('.product-name');
          if (pName) pName.style.color = card.style.color;
        }

        card.onclick = () => this.addItemToOrder(item);
        panel.appendChild(card);
      });
    }
  },

  async addItemToOrder(item) {
    // Si el plato tiene opciones de tamaño / porciones (ej. Todays Soup -> Cup vs Bowl)
    if (item.has_choices) {
      try {
        const res = await fetch(`/api/menu/items/${item.id}/choices`);
        const choices = await res.json();
        if (choices && choices.length > 0) {
          const step = {
            title: `Seleccione Opción para ${item.name}`,
            options: choices.map(c => ({
              id: c.id,
              name: `${c.choice_text} ($${c.price.toFixed(2)})`,
              cost: 0,
              choice_item: c
            }))
          };
          this.modifierSteps = [step];
          this.currentModStepIndex = 0;
          this.pendingItem = null;
          this.openChoiceStep();
          return;
        }
      } catch (e) {
        console.error("Error fetching choices", e);
      }
    }

    if (item.has_modifiers) {
      try {
        const res = await fetch(`/api/menu/items/${item.id}/modifiers`);
        const steps = await res.json();
        if (steps && steps.length > 0) {
          if (steps[0].is_mod_builder) {
            this.openModBuilder(item, steps);
            return;
          }
          this.pendingItem = { ...item, modifiers: [] };
          this.modifierSteps = steps;
          this.currentModStepIndex = 0;
          this.openModifierStep();
          return;
        }
      } catch (e) {
        console.error("Error fetching modifiers", e);
      }
    }

    this.pushOrderItem(item, []);
  },

  // --- CONSTRUCTOR DE MODIFICADORES (MODBUILDER - ALDELO POS) ---
  modBuilderItem: null,
  modBuilderSteps: [],
  modBuilderActiveTabIdx: 0,
  modBuilderSelectedMods: [], // { id, name, cost, tabIdx }
  modBuilderSelectedRowIdx: -1,

  openModBuilder(item, steps) {
    this.modBuilderItem = item;
    this.modBuilderSteps = steps;
    this.modBuilderActiveTabIdx = 0;
    this.modBuilderSelectedMods = [];
    this.modBuilderSelectedRowIdx = -1;

    // Pre-cargar opciones marcadas por defecto en Aldelo
    steps.forEach((st, tIdx) => {
      (st.options || []).forEach(opt => {
        if (opt.default) {
          this.modBuilderSelectedMods.push({
            id: opt.id,
            name: opt.name,
            cost: Number(opt.cost || 0),
            tabIdx: tIdx
          });
        }
      });
    });

    const hdr = document.getElementById('modbuilder-item-header');
    if (hdr) hdr.textContent = (item.name || "PRODUCTO").toUpperCase();

    this.renderModBuilder();
    document.getElementById('modal-mod-builder').classList.add('active');
  },

  cancelModBuilder() {
    document.getElementById('modal-mod-builder').classList.remove('active');
    this.modBuilderItem = null;
    this.modBuilderSteps = [];
    this.modBuilderSelectedMods = [];
    this.modBuilderSelectedRowIdx = -1;
  },

  renderModBuilder() {
    // 1. Pestañas izquierda
    const tabsCol = document.getElementById('modbuilder-tabs-col');
    if (tabsCol) {
      tabsCol.innerHTML = "";
      this.modBuilderSteps.forEach((st, idx) => {
        const countInTab = this.modBuilderSelectedMods.filter(m => m.tabIdx === idx).length;
        const minReq = Number(st.min_select || 0);
        const remaining = Math.max(0, minReq - countInTab);

        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = `modbuilder-tab-btn ${idx === this.modBuilderActiveTabIdx ? 'active' : ''}`;
        let badgeHtml = '';
        if (minReq > 0 && remaining > 0) {
          badgeHtml = `<span class="modbuilder-req-badge">${remaining}</span>`;
        }
        btn.innerHTML = `<span>${st.title}</span>${badgeHtml}`;
        btn.onclick = () => {
          this.modBuilderActiveTabIdx = idx;
          this.renderModBuilder();
        };
        tabsCol.appendChild(btn);
      });
    }

    // 2. Opciones azules centro
    const grid = document.getElementById('modbuilder-options-grid');
    if (grid) {
      grid.innerHTML = "";
      const activeStep = this.modBuilderSteps[this.modBuilderActiveTabIdx];
      if (activeStep) {
        (activeStep.options || []).forEach(opt => {
          const isPicked = this.modBuilderSelectedMods.some(
            m => m.tabIdx === this.modBuilderActiveTabIdx && m.id === opt.id
          );
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = `modbuilder-opt-btn ${isPicked ? 'picked' : ''}`;
          const costHtml = (opt.cost && opt.cost > 0)
            ? `<span class="modsel-mod-price">+$${Number(opt.cost).toFixed(2)}</span>`
            : '';
          btn.innerHTML = `<span>${opt.name}</span>${costHtml}`;
          btn.onclick = () => this.modBuilderPickOption(opt);
          grid.appendChild(btn);
        });
      }
    }

    // 3. Lista blanca derecha
    const list = document.getElementById('modbuilder-selected-list');
    if (list) {
      list.innerHTML = "";
      this.modBuilderSelectedMods.forEach((m, idx) => {
        const row = document.createElement('div');
        row.className = `modbuilder-sel-row ${idx === this.modBuilderSelectedRowIdx ? 'selected' : ''}`;
        const priceStr = (m.cost && m.cost > 0) ? `$${Number(m.cost).toFixed(2)}` : '';
        row.innerHTML = `<span>${m.name}</span><span>${priceStr}</span>`;
        row.onclick = () => {
          this.modBuilderSelectedRowIdx = (this.modBuilderSelectedRowIdx === idx) ? -1 : idx;
          this.renderModBuilder();
        };
        list.appendChild(row);
      });
    }

    // Mostrar/ocultar botón 'Anular todos' igual que Aldelo POS
    const clrBtn = document.getElementById('modbuilder-btn-clearall');
    if (clrBtn) {
      clrBtn.style.visibility = (this.modBuilderSelectedMods.length > 0) ? 'visible' : 'hidden';
    }
  },

  modBuilderClearAll() {
    this.modBuilderSelectedMods = [];
    this.modBuilderSelectedRowIdx = -1;
    this.modBuilderActiveTabIdx = 0;
    this.renderModBuilder();
  },

  modBuilderPickOption(opt) {
    const tIdx = this.modBuilderActiveTabIdx;
    const step = this.modBuilderSteps[tIdx];
    const maxSel = Number(step ? step.max_select : 0);

    // En Aldelo POS, si el grupo tiene un máximo (TypeXMaxSelect > 0) y ya se alcanzó, mostrar alerta exacta
    if (maxSel > 0) {
      const currentCount = this.modBuilderSelectedMods.filter(m => m.tabIdx === tIdx).length;
      if (currentCount >= maxSel) {
        this.showAldeloAlert(
          'Constructor de<br>modificadores',
          '<p>Base maxima de selecciones de modificadores a sido alcanzada</p>'
        );
        return;
      }
    }

    this.modBuilderSelectedMods.push({
      id: opt.id,
      name: opt.name,
      cost: Number(opt.cost || 0),
      tabIdx: tIdx
    });
    this.modBuilderSelectedRowIdx = this.modBuilderSelectedMods.length - 1;

    // Al completar el máximo de la pestaña actual (ej. 1 en TIPO CAFE), cambiar automáticamente a la siguiente pestaña (ej. PARA LLEVAR)
    const countNow = this.modBuilderSelectedMods.filter(m => m.tabIdx === tIdx).length;
    if (maxSel > 0 && countNow >= maxSel && tIdx + 1 < this.modBuilderSteps.length) {
      this.modBuilderActiveTabIdx = tIdx + 1;
    }

    this.renderModBuilder();
  },

  modBuilderScrollSelected(delta) {
    if (this.modBuilderSelectedMods.length === 0) return;
    const cur = this.modBuilderSelectedRowIdx < 0 ? 0 : this.modBuilderSelectedRowIdx;
    this.modBuilderSelectedRowIdx = Math.max(0, Math.min(this.modBuilderSelectedMods.length - 1, cur + delta));
    this.renderModBuilder();
  },

  modBuilderRemoveSelected() {
    if (this.modBuilderSelectedRowIdx < 0 || !this.modBuilderSelectedMods[this.modBuilderSelectedRowIdx]) {
      this.showToast("Seleccione un modificador de la lista para quitar", true);
      return;
    }
    this.modBuilderSelectedMods.splice(this.modBuilderSelectedRowIdx, 1);
    this.modBuilderSelectedRowIdx = Math.min(this.modBuilderSelectedRowIdx, this.modBuilderSelectedMods.length - 1);
    this.renderModBuilder();
  },

  modBuilderChangePrice() {
    if (this.modBuilderSelectedRowIdx < 0 || !this.modBuilderSelectedMods[this.modBuilderSelectedRowIdx]) {
      this.showToast("Seleccione un modificador de la lista para cambiar el precio", true);
      return;
    }
    this.openNumericAmountModal(
      'modbuilder_price',
      'Ingrese el precio<br>del modificador<br>(platillo actual<br>solamente)'
    );
  },

  confirmModBuilder() {
    // Validar selecciones mínimas obligatorias
    for (let i = 0; i < this.modBuilderSteps.length; i++) {
      const st = this.modBuilderSteps[i];
      const minReq = Number(st.min_select || 0);
      if (minReq > 0) {
        const cnt = this.modBuilderSelectedMods.filter(m => m.tabIdx === i).length;
        if (cnt < minReq) {
          this.modBuilderActiveTabIdx = i;
          this.renderModBuilder();
          this.showToast(`Seleccione al menos ${minReq} opción en ${st.title}`, true);
          return;
        }
      }
    }

    const item = this.modBuilderItem;
    const mods = this.modBuilderSelectedMods.map(m => ({
      id: m.id,
      name: m.name,
      cost: Number(m.cost || 0)
    }));
    this.cancelModBuilder();
    if (item) {
      this.pushOrderItem(item, mods);
    }
  },

  openChoiceStep() {
    const step = this.modifierSteps[0];
    const titleEl = document.getElementById('modal-modifier-title');
    if (titleEl) {
      titleEl.textContent = step.title;
    }

    const container = document.getElementById('modal-modifier-options');
    container.innerHTML = "";

    step.options.forEach(opt => {
      const btn = document.createElement('button');
      btn.className = 'mod-option-btn';
      btn.style.cssText = "background: #0070ba; color: #fff; font-size: 18px; font-weight: bold; min-height: 60px; border-radius: 6px;";
      btn.textContent = opt.name;
      btn.onclick = async () => {
        document.getElementById('modal-modifiers').classList.remove('active');
        const chosen = opt.choice_item;
        if (chosen.has_modifiers) {
          try {
            const res = await fetch(`/api/menu/items/${chosen.id}/modifiers`);
            const mSteps = await res.json();
            if (mSteps && mSteps.length > 0) {
              this.pendingItem = { ...chosen, modifiers: [] };
              this.modifierSteps = mSteps;
              this.currentModStepIndex = 0;
              this.openModifierStep();
              return;
            }
          } catch (e) {}
        }
        this.pushOrderItem(chosen, []);
      };
      container.appendChild(btn);
    });

    document.getElementById('modal-modifiers').classList.add('active');
  },

  pushOrderItem(item, modifiers) {
    this.ensureDraftOrderKey();
    const qty = this.pendingQuantity || 1;
    this.orderItems.push({
      item_id: item.id,
      name: item.name,
      unit_price: item.price,
      quantity: qty,
      modifiers: modifiers || []
    });
    if (qty > 1) {
      this.setPendingQuantity(1);
    }
    this.updateTicket();
  },

  // --- MODIFIERS MODAL WITH AUTO-ADVANCE ---
  openModifierStep() {
    const step = this.modifierSteps[this.currentModStepIndex];
    if (!step) {
      if (this.pendingItem) {
        this.pushOrderItem(this.pendingItem, this.pendingItem.modifiers);
      }
      this.closeModifierModal(true);
      return;
    }

    const titleEl = document.getElementById('modal-modifier-title');
    if (titleEl) {
      const stepNum = this.currentModStepIndex + 1;
      const totalSteps = this.modifierSteps.length;
      titleEl.textContent = `${step.title || 'Modificador'} (${stepNum}/${totalSteps}) para ${this.pendingItem.name}...`;
    }

    const container = document.getElementById('modal-modifier-options');
    container.innerHTML = "";

    step.options.forEach(opt => {
      const btn = document.createElement('button');
      btn.className = 'mod-option-btn';
      btn.innerHTML = `
        <div style="font-size: 17px; font-weight: bold;">${opt.name}</div>
        ${opt.cost > 0 ? `<div style="font-size: 13px; color: #ffeb3b; margin-top: 4px;">+$${opt.cost.toFixed(2)}</div>` : ''}
      `;
      btn.onclick = () => {
        this.selectModifierAndAdvance(opt);
      };
      container.appendChild(btn);
    });

    document.getElementById('modal-modifiers').classList.add('active');
  },

  selectModifierAndAdvance(opt) {
    if (this.pendingItem) {
      if (!this.pendingItem.modifiers) this.pendingItem.modifiers = [];
      this.pendingItem.modifiers.push(opt);
    }
    this.currentModStepIndex++;
    this.openModifierStep();
  },

  skipModifierStep() {
    this.currentModStepIndex++;
    this.openModifierStep();
  },

  closeModifierModal(completed = false) {
    document.getElementById('modal-modifiers').classList.remove('active');
    if (!completed && this.pendingItem) {
      this.pushOrderItem(this.pendingItem, this.pendingItem.modifiers);
    }
    this.pendingItem = null;
  },

  // --- TICKET CALCULATIONS & RENDERING ---
  updateTicket() {
    const list = document.getElementById('ticket-items-list');
    list.innerHTML = "";

    const activeItems = this.orderItems.filter(it => !it.cancelled);
    const mobCountEl = document.getElementById('mob-tab-count');
    if (mobCountEl) {
      const totalQty = activeItems.reduce((sum, it) => sum + Number(it.quantity || 1), 0);
      mobCountEl.textContent = String(totalQty);
    }

    if (this.orderItems.length === 0) {
      list.innerHTML = `
        <div style="text-align: center; color: #888; margin-top: 40px;">
          Seleccione platos del menú para armar la comanda
        </div>`;
      document.getElementById('txt-subtotal').textContent = "0,00";
      document.getElementById('txt-tax').textContent = "0,00";
      document.getElementById('txt-grand-total').textContent = "$0,00";
      return;
    }

    let subtotal = 0;

    this.orderItems.forEach((oi, idx) => {
      const isCanc = (oi.cancelled === true);
      let lineTotal = 0;

      if (!isCanc) {
        const modCost = (oi.modifiers || []).reduce((sum, m) => sum + (m.cost || 0), 0);
        const gross = (oi.unit_price + modCost) * oi.quantity;
        const itemDisc = Number(oi.discount_used || 0);
        lineTotal = Math.max(0, gross - itemDisc);
        subtotal += lineTotal;
      }

      const row = document.createElement('div');
      row.className = `ticket-row ${idx === this.selectedTicketItemIndex ? 'selected' : ''} ${isCanc ? 'cancelled' : ''}`;
      
      const sentPrefix = oi.is_existing ? '*' : '';
      let titleStr = `${oi.quantity} ${sentPrefix}${oi.name}`;
      if (isCanc) {
        titleStr += " ** CANCELADO **";
      }

      const priceFmt = isCanc ? '0,00' : lineTotal.toFixed(2).replace('.', ',');

      row.innerHTML = `
        <div class="ticket-row-main" style="${isCanc ? 'color: #ff5252; font-weight: bold;' : ''}">
          <span>${titleStr}</span>
          <span>${priceFmt}</span>
        </div>
        ${(oi.modifiers || []).map(m => `
          <div class="ticket-modifier-item" style="${isCanc ? 'text-decoration: line-through; opacity: 0.6;' : ''}">
            ${m.name} ${(Number(m.cost || 0)).toFixed(2).replace('.', ',')}Cada uno
          </div>
        `).join('')}
        ${(!isCanc && oi.discount_label) ? `
          <div class="ticket-modifier-item" style="color: #0070ba; font-weight: bold;">
            Desc: ${oi.discount_label} (-$${Number(oi.discount_used || 0).toFixed(2).replace('.', ',')})
          </div>
        ` : ''}
      `;
      row.onclick = () => {
        this.selectedTicketItemIndex = (this.selectedTicketItemIndex === idx ? -1 : idx);
        this.updateTicket();
      };
      list.appendChild(row);
    });

    // Apply order-level & cash discounts
    let orderDiscAmt = 0;
    if (this.orderDiscount) {
      if (this.orderDiscount.basis === '1') {
        orderDiscAmt = subtotal * (Number(this.orderDiscount.amount || 0) / 100.0);
      } else {
        orderDiscAmt = Math.min(subtotal, Number(this.orderDiscount.amount || 0));
      }
      const dDiv = document.createElement('div');
      dDiv.style.cssText = "margin-top: 6px; padding-top: 4px; border-top: 1px dashed #666; font-size: 12px; font-weight: bold; color: #0070ba; display: flex; justify-content: space-between;";
      dDiv.innerHTML = `<span>DESC: ${this.orderDiscount.name}</span><span>-$${orderDiscAmt.toFixed(2).replace('.', ',')}</span>`;
      list.appendChild(dDiv);
    }

    let cashDiscAmt = 0;
    if (this.cashDiscountAmount && this.cashDiscountAmount > 0) {
      cashDiscAmt = Math.min(Math.max(0, subtotal - orderDiscAmt), Number(this.cashDiscountAmount));
      const cDiv = document.createElement('div');
      cDiv.style.cssText = "margin-top: 4px; font-size: 12px; font-weight: bold; color: #0070ba; display: flex; justify-content: space-between;";
      cDiv.innerHTML = `<span>DESC. EFECTIVO</span><span>-$${cashDiscAmt.toFixed(2).replace('.', ',')}</span>`;
      list.appendChild(cDiv);
    }

    const netSubtotal = Math.max(0, subtotal - orderDiscAmt - cashDiscAmt);

    // If existing order or editing, display account footer identical to Foto 2
    if (this.currentOrderId) {
      const footerDiv = document.createElement('div');
      footerDiv.style.cssText = "border-top: 1px dashed #333; margin-top: 14px; padding-top: 8px; text-align: center; font-size: 13px; font-weight: bold; color: #111; font-family: 'Courier New', monospace;";
      const timeStr = document.getElementById('ticket-time-now') ? document.getElementById('ticket-time-now').textContent : '';
      footerDiv.innerHTML = `
        <div>&gt;&gt; # de cuenta:   ${this.currentAccountNumber || 1} &lt;&lt;</div>
        ${timeStr ? `<div style="margin-top: 2px; font-weight: normal; font-size: 12px;">${timeStr}</div>` : ''}
      `;
      list.appendChild(footerDiv);
    }

    const taxRate = this.taxRate || 15.0;
    const tax = netSubtotal * (taxRate / 100.0);
    const total = netSubtotal + tax;

    const lblTax = document.getElementById('lbl-tax-rate');
    if (lblTax) lblTax.textContent = `Impuesto`;

    document.getElementById('txt-subtotal').textContent = netSubtotal.toFixed(2).replace('.', ',');
    document.getElementById('txt-tax').textContent = tax.toFixed(2).replace('.', ',');
    document.getElementById('txt-grand-total').textContent = `$${total.toFixed(2).replace('.', ',')}`;

    list.scrollTop = list.scrollHeight;
  },

  // --- COLUMNA CENTRAL DE ACCIONES ALDELO (FOTO 1) ---
  allModifiersCatalog: [],
  modSelLetter: 'ALL',
  modSelAction: 'AGREGAR',
  modSelMultiplier: 1,
  modSelItemIndex: 0,
  modSelAppliedIndex: -1,

  async actionModifiers() {
    const activeItems = this.orderItems.filter(it => !it.cancelled);
    if (activeItems.length === 0) {
      this.showToast("Agregue al menos un plato antes de abrir Modificadores", true);
      return;
    }

    if (this.selectedTicketItemIndex >= 0 && this.orderItems[this.selectedTicketItemIndex] && !this.orderItems[this.selectedTicketItemIndex].cancelled) {
      this.modSelItemIndex = this.selectedTicketItemIndex;
    } else {
      // Seleccionar el último plato activo
      let lastIdx = this.orderItems.length - 1;
      while (lastIdx >= 0 && this.orderItems[lastIdx].cancelled) lastIdx--;
      this.modSelItemIndex = Math.max(0, lastIdx);
    }

    this.modSelLetter = 'ALL';
    this.modSelAction = 'AGREGAR';
    this.modSelMultiplier = 1;
    this.modSelAppliedIndex = -1;

    if (this.allModifiersCatalog.length === 0) {
      try {
        const res = await fetch('/api/modifiers');
        if (res.ok) {
          this.allModifiersCatalog = await res.json();
        }
      } catch (e) {
        console.error("Error cargando modificadores:", e);
      }
    }

    this.modSelSyncUI();
    document.getElementById('modal-modifier-selector').classList.add('active');
  },

  closeModifierSelector() {
    document.getElementById('modal-modifier-selector').classList.remove('active');
    this.updateTicket();
  },

  modSelSetLetter(letter) {
    this.modSelLetter = letter;
    this.modSelSyncUI();
  },

  modSelSetAction(action) {
    this.modSelAction = action;
    this.modSelSyncUI();
  },

  modSelToggleMultiplier(mult) {
    this.modSelMultiplier = (this.modSelMultiplier === mult) ? 1 : mult;
    this.modSelSyncUI();
  },

  modSelSyncUI() {
    // Multiplier buttons
    const b2 = document.getElementById('modsel-btn-2x');
    const b3 = document.getElementById('modsel-btn-3x');
    if (b2) b2.classList.toggle('active', this.modSelMultiplier === 2);
    if (b3) b3.classList.toggle('active', this.modSelMultiplier === 3);

    // Alphabet buttons
    const allBtn = document.getElementById('modsel-alpha-ALL');
    if (allBtn) allBtn.classList.toggle('active', this.modSelLetter === 'ALL');
    document.querySelectorAll('#modsel-alpha-grid .modsel-alpha-btn').forEach(btn => {
      btn.classList.toggle('active', btn.getAttribute('data-letter') === this.modSelLetter);
    });

    // Action buttons
    document.querySelectorAll('.modsel-actions-col .modsel-act-btn').forEach(btn => {
      btn.classList.toggle('active', btn.getAttribute('data-mod-action') === this.modSelAction);
    });

    this.modSelRenderCatalog();
    this.modSelRenderOrderedItems();
    this.modSelRenderAppliedMods();
  },

  modSelRenderCatalog() {
    const grid = document.getElementById('modsel-modifiers-grid');
    if (!grid) return;
    grid.innerHTML = "";

    const actionPrefixes = {
      'NO': ['NO ', 'SIN '],
      'LIGERO': ['LIGERO ', 'LITE '],
      'EXTRA': ['EXTRA '],
      'AGREGAR': ['AGREGAR ', 'ADD '],
      'INTERCAMBIAR': ['INTERCAMBIAR ', 'SUB '],
      'TODOS': null
    };
    const requiredPrefixes = actionPrefixes[this.modSelAction];

    const filtered = this.allModifiersCatalog.filter(m => {
      const upper = (m.name || "").trim().toUpperCase();
      if (!upper) return false;

      // Filtrado exacto como Aldelo POS según la acción seleccionada (No..., Ligero..., Extra..., Agregar..., Intercambiar..., Todos...)
      if (requiredPrefixes) {
        const matchesAction = requiredPrefixes.some(p => upper.startsWith(p));
        if (!matchesAction) return false;
      }

      if (this.modSelLetter === 'ALL') return true;
      if (this.modSelLetter === '#') return /^[0-9]/.test(upper);
      if (this.modSelLetter === '@') return /^[^A-Z0-9]/.test(upper);
      return upper.startsWith(this.modSelLetter);
    });

    if (filtered.length === 0) {
      return;
    }

    filtered.forEach(m => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'modsel-mod-btn';
      const costHtml = (m.cost && m.cost > 0) ? `<span class="modsel-mod-price">$${Number(m.cost).toFixed(2)}</span>` : '';
      btn.innerHTML = `<span>${m.name}</span>${costHtml}`;
      btn.onclick = () => this.modSelApplyModifier(m);
      grid.appendChild(btn);
    });
  },

  showAldeloAlert(badgeHtml, bodyHtml) {
    const badge = document.getElementById('modlocked-badge');
    const body = document.getElementById('modlocked-body');
    if (badge) badge.innerHTML = badgeHtml;
    if (body) body.innerHTML = bodyHtml;
    document.getElementById('modal-mod-locked').classList.add('active');
  },

  showModLockedModal() {
    this.showAldeloAlert(
      'Los modificadores<br>del platillo/bebida<br>no pueden ser<br>cambiados',
      '<p>Los modificadores del platillo/bebida ya enviados no pueden ser cambiados.</p><p>Cancele el platillo/bebida y vuelvalo a ordenar con las modificaciones nuevas.</p>'
    );
  },

  closeModLockedModal() {
    document.getElementById('modal-mod-locked').classList.remove('active');
  },

  modSelCheckEditable() {
    const item = this.orderItems[this.modSelItemIndex];
    if (!item || item.cancelled) {
      this.showToast("Seleccione un artículo válido", true);
      return null;
    }
    if (item.is_existing) {
      this.showModLockedModal();
      return null;
    }
    return item;
  },

  modSelApplyModifier(mod) {
    const item = this.modSelCheckEditable();
    if (!item) return;
    if (!Array.isArray(item.modifiers)) item.modifiers = [];

    const mult = this.modSelMultiplier || 1;
    const multPrefix = mult > 1 ? `${mult}x ` : '';

    const unitCost = Number(mod.cost || 0);
    const finalCost = Number((unitCost * mult).toFixed(2));
    const finalName = `${multPrefix}${mod.name}`.trim();

    item.modifiers.push({
      id: mod.id || 0,
      name: finalName,
      cost: finalCost
    });

    this.modSelAppliedIndex = item.modifiers.length - 1;
    this.modSelMultiplier = 1;
    this.modSelSyncUI();
    this.updateTicket();
  },

  modSelRenderOrderedItems() {
    const list = document.getElementById('modsel-ordered-list');
    if (!list) return;
    list.innerHTML = "";

    this.orderItems.forEach((oi, idx) => {
      if (oi.cancelled) return;
      const row = document.createElement('div');
      row.className = `modsel-order-row ${idx === this.modSelItemIndex ? 'selected' : ''}`;
      const sentPrefix = oi.is_existing ? '*' : '';
      const modCost = (oi.modifiers || []).reduce((s, m) => s + Number(m.cost || 0), 0);
      const total = ((Number(oi.unit_price || 0) + modCost) * Number(oi.quantity || 1)).toFixed(2);
      row.innerHTML = `<span>${oi.quantity} ${sentPrefix}${oi.name}</span><span>$${total}</span>`;
      row.onclick = () => {
        this.modSelItemIndex = idx;
        this.modSelAppliedIndex = -1;
        this.modSelRenderOrderedItems();
        this.modSelRenderAppliedMods();
      };
      list.appendChild(row);
    });
  },

  modSelRenderAppliedMods() {
    const list = document.getElementById('modsel-applied-list');
    if (!list) return;
    list.innerHTML = "";

    const item = this.orderItems[this.modSelItemIndex];
    if (!item || !item.modifiers || item.modifiers.length === 0) return;

    item.modifiers.forEach((m, idx) => {
      const row = document.createElement('div');
      row.className = `modsel-applied-row ${idx === this.modSelAppliedIndex ? 'selected' : ''}`;
      const costStr = Number(m.cost || 0).toFixed(2);
      row.textContent = `${m.name} ${costStr}Cada uno`;
      row.onclick = () => {
        this.modSelAppliedIndex = (this.modSelAppliedIndex === idx) ? -1 : idx;
        this.modSelRenderAppliedMods();
      };
      list.appendChild(row);
    });
  },

  modSelScrollItems(delta) {
    const validIdx = this.orderItems
      .map((it, i) => (!it.cancelled ? i : -1))
      .filter(i => i >= 0);
    if (validIdx.length === 0) return;
    const pos = validIdx.indexOf(this.modSelItemIndex);
    const nextPos = Math.max(0, Math.min(validIdx.length - 1, (pos === -1 ? 0 : pos) + delta));
    this.modSelItemIndex = validIdx[nextPos];
    this.modSelAppliedIndex = -1;
    this.modSelRenderOrderedItems();
    this.modSelRenderAppliedMods();
  },

  modSelScrollApplied(delta) {
    const item = this.orderItems[this.modSelItemIndex];
    if (!item || !item.modifiers || item.modifiers.length === 0) return;
    const next = Math.max(0, Math.min(item.modifiers.length - 1, (this.modSelAppliedIndex < 0 ? 0 : this.modSelAppliedIndex) + delta));
    this.modSelAppliedIndex = next;
    this.modSelRenderAppliedMods();
  },

  modSelRemoveSelectedMod() {
    const item = this.modSelCheckEditable();
    if (!item) return;
    if (!item.modifiers || this.modSelAppliedIndex < 0 || !item.modifiers[this.modSelAppliedIndex]) {
      this.showToast("Seleccione un modificador de la lista inferior para quitar", true);
      return;
    }
    item.modifiers.splice(this.modSelAppliedIndex, 1);
    this.modSelAppliedIndex = Math.min(this.modSelAppliedIndex, item.modifiers.length - 1);
    this.modSelRenderOrderedItems();
    this.modSelRenderAppliedMods();
    this.updateTicket();
  },

  modSelChangePrice() {
    const item = this.modSelCheckEditable();
    if (!item) return;
    if (!item.modifiers || this.modSelAppliedIndex < 0 || !item.modifiers[this.modSelAppliedIndex]) {
      this.showToast("Seleccione primero un modificador aplicado en la lista inferior", true);
      return;
    }
    this.openNumericAmountModal(
      'modsel_price',
      'Ingrese el precio<br>del modificador<br>(platillo actual<br>solamente)'
    );
  },

  modSelManualEntry() {
    if (!this.modSelCheckEditable()) return;
    this.keyboardModalMode = 'manual_modifier';
    const badge = document.getElementById('aldelo-reason-badge');
    if (badge) badge.innerHTML = 'Entrada manual<br>de modificador';
    const closeBtn = document.getElementById('aldelo-kbd-close-btn');
    if (closeBtn) closeBtn.style.display = 'flex';
    const inp = document.getElementById('cancel-reason-input');
    if (inp) {
      inp.value = "";
      inp.placeholder = "Escriba el modificador manual...";
    }
    this.reasonCapsLock = true;
    this.updateReasonKeyboardCapsUI();
    document.getElementById('modal-cancel-reason').classList.add('active');
    if (inp) setTimeout(() => inp.focus(), 60);
  },

  modSelAddNote() {
    if (!this.modSelCheckEditable()) return;
    this.keyboardModalMode = 'modifier_note';
    const badge = document.getElementById('aldelo-reason-badge');
    if (badge) badge.innerHTML = 'Ingrese nota<br>para cocina';
    const closeBtn = document.getElementById('aldelo-kbd-close-btn');
    if (closeBtn) closeBtn.style.display = 'flex';
    const inp = document.getElementById('cancel-reason-input');
    if (inp) {
      inp.value = "";
      inp.placeholder = "Escriba la nota especial...";
    }
    this.reasonCapsLock = true;
    this.updateReasonKeyboardCapsUI();
    document.getElementById('modal-cancel-reason').classList.add('active');
    if (inp) setTimeout(() => inp.focus(), 60);
  },

  actionQuantity() {
    this.openQuantityModal();
  },

  actionReorder() {
    if (this.selectedTicketItemIndex < 0 || !this.orderItems[this.selectedTicketItemIndex]) {
      this.showToast("Seleccione un plato del ticket primero", true);
      return;
    }
    const item = this.orderItems[this.selectedTicketItemIndex];
    if (item.cancelled) return;
    const clone = JSON.parse(JSON.stringify(item));
    delete clone.tx_id;
    clone.cancelled = false;
    this.orderItems.push(clone);
    this.selectedTicketItemIndex = this.orderItems.length - 1;
    this.updateTicket();
    this.showToast(`Re-ordenado: ${clone.name}`);
  },

  // --- DESCUENTOS (4 VENTANAS ALDELO POS) ---
  discountsCatalog: [],
  discountMode: 'order', // 'order' | 'item'
  discountTargetItemIndex: -1,
  orderDiscount: null,
  cashDiscountAmount: 0,
  discountCashDigits: "",

  actionDiscount() {
    const activeItems = this.orderItems.filter(it => !it.cancelled);
    if (activeItems.length === 0) {
      this.showToast("No hay artículos en la comanda para descontar", true);
      return;
    }
    document.getElementById('modal-discount-type').classList.add('active');
  },

  closeDiscountTypeModal() {
    document.getElementById('modal-discount-type').classList.remove('active');
  },

  async openDiscountSelectModal(mode = 'order', itemIdx = -1) {
    this.discountMode = mode;
    this.discountTargetItemIndex = itemIdx;
    document.getElementById('modal-discount-type').classList.remove('active');
    document.getElementById('modal-discount-items').classList.remove('active');

    if (this.discountsCatalog.length === 0) {
      try {
        const res = await fetch('/api/discounts');
        if (res.ok) this.discountsCatalog = await res.json();
      } catch (e) {
        console.error("Error cargando descuentos:", e);
      }
    }

    const grid = document.getElementById('discount-select-grid');
    if (grid) {
      grid.innerHTML = "";
      const list = this.discountsCatalog.filter(d => {
        if (mode === 'order' && d.order_not_avail) return false;
        if (mode === 'item' && d.item_not_avail) return false;
        return true;
      });
      list.forEach(d => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'aldelo-disc-blue-card';
        const valText = (d.basis === '1')
          ? `-${Number(d.amount)}%`
          : `-$${Number(d.amount).toFixed(2)}`;
        btn.innerHTML = `
          <span class="disc-sub">Identificación del descuento: ${d.id}</span>
          <span>${d.name}</span>
          <span class="disc-val">${valText}</span>
        `;
        btn.onclick = () => this.applySelectedDiscount(d);
        grid.appendChild(btn);
      });
    }

    document.getElementById('modal-discount-select').classList.add('active');
  },

  closeDiscountSelectModal() {
    document.getElementById('modal-discount-select').classList.remove('active');
  },

  openDiscountItemsModal() {
    document.getElementById('modal-discount-type').classList.remove('active');
    const grid = document.getElementById('discount-items-grid');
    if (grid) {
      grid.innerHTML = "";
      this.orderItems.forEach((oi, idx) => {
        if (oi.cancelled) return;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'aldelo-disc-blue-card';
        const modsHtml = (oi.modifiers || [])
          .map(m => `<span class="disc-sub">(${m.name})</span>`)
          .join('');
        btn.innerHTML = `
          <span>${oi.quantity}</span>
          <span>${oi.name}</span>
          ${modsHtml}
        `;
        btn.onclick = () => this.openDiscountSelectModal('item', idx);
        grid.appendChild(btn);
      });
    }
    document.getElementById('modal-discount-items').classList.add('active');
  },

  closeDiscountItemsModal() {
    document.getElementById('modal-discount-items').classList.remove('active');
  },

  async applySelectedDiscount(disc) {
    document.getElementById('modal-discount-select').classList.remove('active');

    if (this.discountMode === 'item' && this.discountTargetItemIndex >= 0) {
      const item = this.orderItems[this.discountTargetItemIndex];
      if (!item || item.cancelled) return;
      const prevDiscId = item.discount_id;
      const prevDiscLabel = item.discount_label;
      const prevDiscUsed = item.discount_used;

      const modCost = (item.modifiers || []).reduce((s, m) => s + Number(m.cost || 0), 0);
      const gross = (Number(item.unit_price || 0) + modCost) * Number(item.quantity || 1);
      const discUsed = (disc.basis === '1')
        ? Number((gross * (Number(disc.amount) / 100.0)).toFixed(2))
        : Number(Math.min(gross, Number(disc.amount)).toFixed(2));
      item.discount_id = disc.id;
      item.discount_label = disc.name;
      item.discount_used = discUsed;

      if (this.currentOrderId && item.tx_id) {
        try {
          const res = await fetch(`/api/orders/${this.currentOrderId}/discount`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              mode: 'item',
              discount_id: disc.id,
              tx_id: item.tx_id,
              employee_id: this.currentWaiter ? this.currentWaiter.id : 1
            })
          });
          if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            item.discount_id = prevDiscId;
            item.discount_label = prevDiscLabel;
            item.discount_used = prevDiscUsed;
            this.updateTicket();
            this.showToast(err.detail || "No se pudo aplicar el descuento al artículo", true);
            return;
          }
        } catch (e) {
          console.error("Error aplicando descuento artículo:", e);
          item.discount_id = prevDiscId;
          item.discount_label = prevDiscLabel;
          item.discount_used = prevDiscUsed;
          this.updateTicket();
          this.showToast("Error de conexión al aplicar descuento", true);
          return;
        }
      }
      this.updateTicket();
      this.showToast(`Descuento aplicado a ${item.name}: ${disc.name}`);
      return;
    }

    // Descuento a toda la orden
    const prevOrderDisc = this.orderDiscount;
    this.orderDiscount = disc;
    if (this.currentOrderId) {
      try {
        const res = await fetch(`/api/orders/${this.currentOrderId}/discount`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            mode: 'order',
            discount_id: disc.id,
            employee_id: this.currentWaiter ? this.currentWaiter.id : 1
          })
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          this.orderDiscount = prevOrderDisc;
          this.updateTicket();
          this.showToast(err.detail || "No se pudo aplicar el descuento a la orden", true);
          return;
        }
      } catch (e) {
        console.error("Error aplicando descuento orden:", e);
        this.orderDiscount = prevOrderDisc;
        this.updateTicket();
        this.showToast("Error de conexión al aplicar descuento", true);
        return;
      }
    }
    this.updateTicket();
    this.showToast(`Descuento aplicado a la orden: ${disc.name}`);
  },

  numericAmountMode: 'cash_discount',

  openNumericAmountModal(mode, badgeHtml) {
    this.numericAmountMode = mode;
    const badge = document.getElementById('discount-cash-badge');
    if (badge) badge.innerHTML = badgeHtml;
    this.discountCashDigits = "";
    this.updateDiscountCashDisplay();
    document.getElementById('modal-discount-cash').classList.add('active');
  },

  openDiscountCashModal() {
    document.getElementById('modal-discount-type').classList.remove('active');
    this.openNumericAmountModal('cash_discount', 'Ingrese la cantidad<br>del descuento');
  },

  closeDiscountCashModal() {
    document.getElementById('modal-discount-cash').classList.remove('active');
  },

  updateDiscountCashDisplay() {
    const el = document.getElementById('discount-cash-display');
    if (!el) return;
    if (!this.discountCashDigits) {
      el.textContent = "";
      return;
    }
    const cents = parseInt(this.discountCashDigits, 10) || 0;
    el.textContent = `$${(cents / 100.0).toFixed(2)}`;
  },

  discountCashPress(digit) {
    if (this.discountCashDigits.length < 7) {
      this.discountCashDigits += String(digit);
      this.updateDiscountCashDisplay();
    }
  },

  discountCashBackspace() {
    this.discountCashDigits = this.discountCashDigits.slice(0, -1);
    this.updateDiscountCashDisplay();
  },

  async confirmDiscountCash() {
    const cents = parseInt(this.discountCashDigits, 10) || 0;
    const amount = Number((cents / 100.0).toFixed(2));
    this.closeDiscountCashModal();

    if (this.numericAmountMode === 'modbuilder_price') {
      if (this.modBuilderSelectedMods[this.modBuilderSelectedRowIdx]) {
        this.modBuilderSelectedMods[this.modBuilderSelectedRowIdx].cost = amount;
        this.renderModBuilder();
        this.showToast(`Precio del modificador: $${amount.toFixed(2)}`);
      }
      return;
    }

    if (this.numericAmountMode === 'modsel_price') {
      const item = this.orderItems[this.modSelItemIndex];
      if (item && item.modifiers && item.modifiers[this.modSelAppliedIndex]) {
        item.modifiers[this.modSelAppliedIndex].cost = amount;
        this.modSelRenderOrderedItems();
        this.modSelRenderAppliedMods();
        this.updateTicket();
        this.showToast(`Precio del modificador: $${amount.toFixed(2)}`);
      }
      return;
    }

    if (amount <= 0) {
      this.cashDiscountAmount = 0;
      this.updateTicket();
      return;
    }
    const prevCashDisc = this.cashDiscountAmount;
    this.cashDiscountAmount = amount;
    if (this.currentOrderId) {
      try {
        const res = await fetch(`/api/orders/${this.currentOrderId}/discount`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            mode: 'cash',
            cash_amount: amount,
            employee_id: this.currentWaiter ? this.currentWaiter.id : 1
          })
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          this.cashDiscountAmount = prevCashDisc;
          this.updateTicket();
          this.showToast(err.detail || "No se pudo aplicar el descuento en efectivo", true);
          return;
        }
      } catch (e) {
        console.error("Error aplicando descuento en efectivo:", e);
        this.cashDiscountAmount = prevCashDisc;
        this.updateTicket();
        this.showToast("Error de conexión al aplicar descuento en efectivo", true);
        return;
      }
    }
    this.updateTicket();
    this.showToast(`Descuento en efectivo aplicado: -$${amount.toFixed(2)}`);
  },
  actionSurcharge() { this.showToast("Función Sobrecargo"); },
  actionHold() { this.showToast("Plato marcado en Espera"); },
  actionDetails() {
    if (this.selectedTicketItemIndex >= 0) {
      const it = this.orderItems[this.selectedTicketItemIndex];
      this.showToast(`${it.name} - $${(it.unit_price || 0).toFixed(2)}`);
    }
  },
  actionWeight() { this.showToast("Balanza no conectada"); },
  // --- DIVIDIR LA ORDEN (ALDELO POS SPLIT CHECK) ---
  splitChecks: [],
  splitSelectedKeys: new Set(),
  splitMode: 'platillo',

  actionSplit() {
    const activeItems = this.orderItems
      .map((oi, idx) => ({ ...oi, _splitKey: `${idx}_${oi.tx_id || 'new'}` }))
      .filter(oi => !oi.cancelled);
    if (activeItems.length === 0) {
      this.showToast("No hay platos en la orden para dividir", true);
      return;
    }
    this.splitChecks = [activeItems];
    this.splitSelectedKeys = new Set();
    this.splitMode = 'platillo';
    const modeEl = document.getElementById('split-mode-label');
    if (modeEl) modeEl.textContent = 'POR: Platillo';
    this.renderSplitChecks();
    document.getElementById('modal-split-order').classList.add('active');
  },

  closeSplitOrderModal() {
    document.getElementById('modal-split-order').classList.remove('active');
    this.splitChecks = [];
    this.splitSelectedKeys = new Set();
  },

  splitAddCheck() {
    this.splitChecks.push([]);
    // Si ya había platos seleccionados, moverlos automáticamente a la nueva cuenta agregada
    if (this.splitSelectedKeys.size > 0) {
      this.splitMoveSelectedTo(this.splitChecks.length - 1);
    } else {
      this.renderSplitChecks();
    }
  },

  splitRemoveEmptyCheck() {
    if (this.splitChecks.length <= 1) return;
    const lastIdx = this.splitChecks.length - 1;
    if (this.splitChecks[lastIdx].length === 0) {
      this.splitChecks.pop();
      this.renderSplitChecks();
    } else {
      this.showToast("Mueva los platos de la última cuenta antes de quitarla", true);
    }
  },

  splitSelectAll() {
    const first = this.splitChecks[0] || [];
    if (first.length === 0) return;
    const allSelected = first.every(it => this.splitSelectedKeys.has(it._splitKey));
    if (allSelected) {
      this.splitSelectedKeys.clear();
    } else {
      first.forEach(it => this.splitSelectedKeys.add(it._splitKey));
    }
    this.renderSplitChecks();
  },

  splitToggleMode() {
    this.splitMode = (this.splitMode === 'platillo') ? 'igual' : 'platillo';
    const modeEl = document.getElementById('split-mode-label');
    if (modeEl) modeEl.textContent = (this.splitMode === 'platillo') ? 'POR: Platillo' : 'POR: Igual';
  },

  splitToggleItem(key, event) {
    if (event) event.stopPropagation();
    if (this.splitSelectedKeys.has(key)) {
      this.splitSelectedKeys.delete(key);
    } else {
      this.splitSelectedKeys.add(key);
    }
    this.renderSplitChecks();
  },

  splitMoveSelectedTo(targetCheckIdx) {
    if (this.splitSelectedKeys.size === 0) return;
    const moving = [];
    this.splitChecks = this.splitChecks.map((chk, cIdx) => {
      if (cIdx === targetCheckIdx) return chk;
      const keep = [];
      chk.forEach(it => {
        if (this.splitSelectedKeys.has(it._splitKey)) {
          moving.push(it);
        } else {
          keep.push(it);
        }
      });
      return keep;
    });
    this.splitChecks[targetCheckIdx].push(...moving);
    this.splitSelectedKeys.clear();
    this.renderSplitChecks();
  },

  splitScrollPaper(checkIdx, delta) {
    const paper = document.getElementById(`split-paper-${checkIdx}`);
    if (paper) paper.scrollTop += delta;
  },

  renderSplitChecks() {
    const row = document.getElementById('split-checks-row');
    const cntEl = document.getElementById('split-check-count');
    const remEl = document.getElementById('split-remove-label');
    if (cntEl) cntEl.textContent = String(this.splitChecks.length);
    if (remEl) remEl.textContent = (this.splitChecks.length > 1 && this.splitChecks[this.splitChecks.length - 1].length === 0) ? 'Quitar' : '';
    if (!row) return;
    row.innerHTML = "";

    const hasSelection = this.splitSelectedKeys.size > 0;

    this.splitChecks.forEach((chk, cIdx) => {
      const col = document.createElement('div');
      col.className = `split-check-col ${hasSelection ? 'target-hint' : ''}`;

      const paper = document.createElement('div');
      paper.className = 'split-check-paper';
      paper.id = `split-paper-${cIdx}`;
      paper.onclick = () => this.splitMoveSelectedTo(cIdx);

      chk.forEach(it => {
        const isSel = this.splitSelectedKeys.has(it._splitKey);
        const modCost = (it.modifiers || []).reduce((s, m) => s + Number(m.cost || 0), 0);
        const total = ((Number(it.unit_price || 0) + modCost) * Number(it.quantity || 1)).toFixed(2);
        const itemDiv = document.createElement('div');
        itemDiv.className = `split-item-row ${isSel ? 'selected' : ''}`;
        itemDiv.innerHTML = `
          <div>${it.name} $${total}</div>
          ${(it.modifiers || []).map(m => `<div class="split-item-mod">${m.name}</div>`).join('')}
        `;
        itemDiv.onclick = (ev) => this.splitToggleItem(it._splitKey, ev);
        paper.appendChild(itemDiv);
      });

      const footer = document.createElement('div');
      footer.className = 'split-check-footer';
      footer.innerHTML = `
        <button type="button" class="split-foot-btn" onclick="app.splitScrollPaper(${cIdx}, -80)">▲</button>
        <div class="split-foot-num">${cIdx + 1}</div>
        <button type="button" class="split-foot-btn" onclick="app.splitScrollPaper(${cIdx}, 80)">▼</button>
      `;

      col.appendChild(paper);
      col.appendChild(footer);
      row.appendChild(col);
    });
  },

  async confirmSplitOrder() {
    const newChecks = this.splitChecks.slice(1).filter(chk => chk.length > 0);
    if (newChecks.length === 0) {
      this.closeSplitOrderModal();
      return;
    }

    if (!this.currentOrderId) {
      this.showToast("Envíe primero la orden (Listo) antes de dividir la cuenta", true);
      return;
    }

    const splitsPayload = newChecks.map(chk => chk.map(it => it.tx_id).filter(Boolean));
    const hasValidTxs = splitsPayload.some(arr => arr.length > 0);
    if (!hasValidTxs) {
      this.showToast("Solo se pueden dividir platos ya comandados (con asterisco *)", true);
      return;
    }

    try {
      const res = await fetch(`/api/orders/${this.currentOrderId}/split`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ splits: splitsPayload })
      });
      if (!res.ok) {
        const err = await res.json();
        throw new Error(err.detail || "No se pudo dividir la orden");
      }
      const data = await res.json();
      const totalCreated = (data.created_order_ids || []).length;
      this.closeSplitOrderModal();
      this.showToast(`¡Orden dividida en ${totalCreated + 1} cuentas!`);
      if (this.selectedTable && this.selectedTable.id) {
        await this.openTableChecks(this.selectedTable.id);
      } else {
        await this.openExistingOrder(this.currentOrderId);
      }
    } catch (e) {
      this.showToast(e.message, true);
    }
  },
  // --- COMBINAR ORDENES (ALDELO POS) ---
  combineCandidates: [],
  combineSelectedIds: new Set(),
  combineSearchFilter: "",

  async actionCombine() {
    if (!this.currentOrderId) {
      this.showToast("Envíe primero la orden (Listo) antes de combinarla con otra", true);
      return;
    }

    this.combineSelectedIds = new Set();
    this.combineSearchFilter = "";

    const wName = this.currentWaiter ? (this.currentWaiter.first_name || this.currentWaiter.name || "MESERO") : "MESERO";
    const hdr = document.getElementById('combine-waiter-header');
    if (hdr) hdr.textContent = `${wName} 's Ordenes`;

    try {
      // Solo órdenes de tipo Mesas (type_filter=1), sin Para Llevar ni otros tipos
      const res = await fetch('/api/recall-orders?type_filter=1');
      if (!res.ok) throw new Error("No se pudieron cargar las órdenes abiertas");
      const list = await res.json();
      this.combineCandidates = (list || [])
        .filter(o => Number(o.order_id) !== Number(this.currentOrderId) && !o.is_paid && String(o.order_type_id || '1') === '1')
        .sort((a, b) => {
          const cmpTable = String(a.table || '').localeCompare(String(b.table || ''), 'es', { numeric: true, sensitivity: 'base' });
          if (cmpTable !== 0) return cmpTable;
          return Number(a.order_id) - Number(b.order_id);
        });
    } catch (e) {
      this.showToast(e.message, true);
      return;
    }

    this.renderCombineOrders();
    document.getElementById('modal-combine-orders').classList.add('active');
  },

  closeCombineOrdersModal() {
    document.getElementById('modal-combine-orders').classList.remove('active');
    this.combineCandidates = [];
    this.combineSelectedIds = new Set();
  },

  combinePromptSearch() {
    const q = prompt("Buscar por # de Orden o Mesa (deje vacío para ver todas):", this.combineSearchFilter || "");
    if (q !== null) {
      this.combineSearchFilter = q.trim().toLowerCase();
      this.renderCombineOrders();
    }
  },

  renderCombineOrders() {
    const grid = document.getElementById('combine-orders-grid');
    if (!grid) return;
    grid.innerHTML = "";

    const filtered = this.combineCandidates.filter(o => {
      if (!this.combineSearchFilter) return true;
      const oidStr = String(o.order_id || '');
      const tblStr = String(o.table || '').toLowerCase();
      return oidStr.includes(this.combineSearchFilter) || tblStr.includes(this.combineSearchFilter);
    });

    if (filtered.length === 0) {
      grid.innerHTML = `<div style="color:#ccc; font-size:16px; padding:30px; width:100%; text-align:center;">No hay otras órdenes abiertas para combinar</div>`;
      return;
    }

    filtered.forEach(o => {
      const oid = Number(o.order_id);
      const isSel = this.combineSelectedIds.has(oid);
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `combine-order-card ${isSel ? 'selected' : ''}`;
      const amt = `$${Number(o.amount || 0).toFixed(2)}`;
      const timeStr = o.time || '';
      const tblLabel = o.table ? `MESA: ${o.table}` : (o.order_type || 'Mesas');
      btn.innerHTML = `
        <div># de Orden: ${oid}</div>
        <div>${amt} &nbsp; ${timeStr}</div>
        <div>${tblLabel}</div>
      `;
      btn.onclick = () => {
        this.openCombineConfirmModal(oid);
      };
      grid.appendChild(btn);
    });
  },

  combinePreviewOrderId: null,

  async openCombineConfirmModal(orderId) {
    try {
      const res = await fetch(`/api/orders/${orderId}`);
      if (!res.ok) throw new Error("No se pudo cargar el detalle de la orden");
      const order = await res.json();
      this.combinePreviewOrderId = orderId;

      const setTxt = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
      setTxt('comb-waiter-name', `Mesero: ${order.waiter_name || '-'}`);
      setTxt('comb-station-txt', `Estación: ${order.station_id || 1}`);
      setTxt('comb-order-id-txt', `# de Orden: ${order.order_id}`);
      setTxt('comb-order-type-txt', order.order_type || 'Mesas');
      setTxt('comb-table-name-txt', `Mesa: ${order.table_text || order.table_id || '-'}`);
      setTxt('comb-guests-txt', `Personas: ${order.guests || 1}`);
      const combCustRow = document.getElementById('comb-customer-row');
      const combCustTxt = document.getElementById('comb-customer-name-txt');
      if (combCustRow && combCustTxt) {
        if (order.customer_name) {
          combCustTxt.textContent = `Cliente: ${order.customer_name}`;
          combCustRow.style.display = 'flex';
        } else {
          combCustTxt.textContent = '';
          combCustRow.style.display = 'none';
        }
      }
      setTxt('comb-account-num-txt', `>> # de cuenta:   ${order.account_number || 1} <<`);
      setTxt('comb-datetime-txt', order.order_datetime || '');

      const listEl = document.getElementById('comb-ticket-items-list');
      if (listEl) {
        listEl.innerHTML = "";
        (order.items || []).forEach(it => {
          if (it.cancelled) return;
          const line = document.createElement('div');
          line.className = 'rev-item-line';
          const price = ((Number(it.unit_price || 0)) * Number(it.quantity || 1)).toFixed(2).replace('.', ',');
          line.innerHTML = `<span>${it.quantity} *${it.name}</span><span>${price}</span>`;
          listEl.appendChild(line);
          (it.modifiers || []).forEach(m => {
            const ml = document.createElement('div');
            ml.className = 'rev-mod-line';
            ml.textContent = `${m.name} ${Number(m.cost || 0).toFixed(2).replace('.', ',')}Cada uno`;
            listEl.appendChild(ml);
          });
        });
      }

      const sub = Number(order.subtotal || 0);
      const tax = Number(order.tax_amount || 0);
      const tot = Number(order.total_due || (sub + tax));
      setTxt('comb-subtotal-val', sub.toFixed(2).replace('.', ','));
      setTxt('comb-tax-val', tax.toFixed(2).replace('.', ','));
      setTxt('comb-total-due-val', `$${tot.toFixed(2).replace('.', ',')}`);

      document.getElementById('modal-combine-confirm').classList.add('active');
    } catch (e) {
      this.showToast(e.message, true);
    }
  },

  scrollCombineConfirm(delta) {
    const el = document.getElementById('comb-ticket-items-list');
    if (el) el.scrollTop += delta;
  },

  cancelCombineConfirm() {
    this.combinePreviewOrderId = null;
    document.getElementById('modal-combine-confirm').classList.remove('active');
  },

  async printCombineConfirmOrder() {
    if (!this.combinePreviewOrderId) return;
    try {
      const res = await fetch(`/api/orders/${this.combinePreviewOrderId}/print-check${this.getPrintCheckQuery()}`, { method: 'POST' });
      const data = await res.json();
      if (data.success) {
        this.showToast(`Precuenta de Orden #${this.combinePreviewOrderId} impresa`);
      } else {
        this.showToast("No se pudo imprimir la precuenta", true);
      }
    } catch (e) {
      this.showToast("Error al imprimir precuenta", true);
    }
  },

  async executeCombineConfirm() {
    if (!this.combinePreviewOrderId || !this.currentOrderId) {
      this.cancelCombineConfirm();
      return;
    }
    const sourceId = this.combinePreviewOrderId;
    try {
      const res = await fetch(`/api/orders/${this.currentOrderId}/combine`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source_order_ids: [sourceId] })
      });
      if (!res.ok) {
        const err = await res.json();
        throw new Error(err.detail || "No se pudo combinar la orden");
      }
      this.cancelCombineConfirm();
      this.closeCombineOrdersModal();
      const targetTable = this.selectedTable ? this.selectedTable.number : '';
      this.showToast(`¡Orden #${sourceId} combinada en Mesa ${targetTable}!`);
      await this.openExistingOrder(this.currentOrderId);
    } catch (e) {
      this.showToast(e.message, true);
    }
  },

  async confirmCombineOrders() {
    this.closeCombineOrdersModal();
  },

  // --- MODAL CANTIDAD (FLUJO ALDELO: CANTIDAD -> SELECCIONAR PRODUCTO) ---
  setPendingQuantity(q) {
    const qty = Math.max(1, parseInt(q, 10) || 1);
    this.pendingQuantity = qty;
    const btn = document.getElementById('btn-action-quantity');
    if (btn) {
      if (qty > 1) {
        btn.textContent = `Cantidad (${qty}x)`;
        btn.classList.add('ac-btn-qty-active');
      } else {
        btn.textContent = 'Cantidad';
        btn.classList.remove('ac-btn-qty-active');
      }
    }
  },
  openQuantityModal() {
    this.qtyInputStr = "";
    const box = document.getElementById('qty-display-box');
    if (box) box.textContent = "";
    document.getElementById('modal-quantity').classList.add('active');
  },
  closeQuantityModal() {
    document.getElementById('modal-quantity').classList.remove('active');
  },
  qtyPress(digit) {
    if (this.qtyInputStr === "0") {
      this.qtyInputStr = digit;
    } else if (this.qtyInputStr.length < 3) {
      this.qtyInputStr += digit;
    }
    const box = document.getElementById('qty-display-box');
    if (box) box.textContent = this.qtyInputStr;
  },
  qtyBackspace() {
    this.qtyInputStr = this.qtyInputStr.slice(0, -1);
    const box = document.getElementById('qty-display-box');
    if (box) box.textContent = this.qtyInputStr;
  },
  qtyClear() {
    this.qtyInputStr = "";
    const box = document.getElementById('qty-display-box');
    if (box) box.textContent = "";
  },
  qtyCancel() {
    this.qtyInputStr = "";
    this.closeQuantityModal();
  },
  confirmQuantity() {
    const q = parseInt(this.qtyInputStr, 10);
    if (!q || q < 1) {
      this.setPendingQuantity(1);
      this.closeQuantityModal();
      return;
    }
    this.setPendingQuantity(q);
    this.closeQuantityModal();
    if (this.mobileMode) this.setMobileOrderTab('menu');
    this.showToast(`Cantidad: ${q}x — Seleccione el producto`);
  },

  // --- FLUJO COMPLETO CANCELAR / REDUCIR ARTÍCULOS (SIN CLAVE AL ABRIR -> CLAVE NIVEL ALDELO AL REDUCIR/CANCELAR -> PERDIDAS/NO PERDIDAS -> RAZÓN -> NOTIFICAR) ---
  openCancelItemFlow() {
    if (this.orderItems.length === 0) {
      this.showToast("No hay artículos en la comanda para cancelar", true);
      return;
    }
    // Sin clave al presionar Cancelar: abrir directamente Reducir artículos existentes
    this.reduceSnapshot = JSON.parse(JSON.stringify(this.orderItems));
    this.cancelAuthorizedEmployee = null;
    this.pendingCancelAction = null;
    this.cancelIsLoss = false;
    this.cancelReason = "";
    this.openReduceItemsModal();
  },

  openCancelPinModal(actionType) {
    this.pendingCancelAction = actionType;
    this.cancelPinEntered = "";
    const disp = document.getElementById('cancel-pin-display');
    if (disp) disp.textContent = "";
    document.getElementById('modal-cancel-pin').classList.add('active');
  },

  closeCancelPinModal() {
    this.pendingCancelAction = null;
    this.cancelPinEntered = "";
    document.getElementById('modal-cancel-pin').classList.remove('active');
  },

  cancelPinPress(digit) {
    if (this.cancelPinEntered.length < 6) {
      this.cancelPinEntered += digit;
      document.getElementById('cancel-pin-display').textContent = "•".repeat(this.cancelPinEntered.length);
    }
  },

  cancelPinBackspace() {
    this.cancelPinEntered = this.cancelPinEntered.slice(0, -1);
    document.getElementById('cancel-pin-display').textContent = "•".repeat(this.cancelPinEntered.length);
  },

  cancelPinClear() {
    this.cancelPinEntered = "";
    document.getElementById('cancel-pin-display').textContent = "";
  },

  async submitCancelPin() {
    if (!this.cancelPinEntered) {
      this.showToast("Ingrese un código de acceso", true);
      return;
    }
    try {
      const res = await fetch('/api/auth/pin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin: this.cancelPinEntered, action: 'void' })
      });
      if (res.ok) {
        const data = await res.json();
        this.cancelAuthorizedEmployee = data.employee || { id: 1, name: "Supervisor" };
        const actionToRun = this.pendingCancelAction;
        this.closeCancelPinModal();
        this.showToast(`Autorizado: ${this.cancelAuthorizedEmployee.name}`);
        if (actionToRun === 'reduce') {
          this.reduceSelectedItemQty();
        } else if (actionToRun === 'cancel_line') {
          this.cancelSelectedLine();
        }
      } else {
        let errMsg = "Código de acceso incorrecto o sin permiso para anular";
        try {
          const errData = await res.json();
          if (errData && errData.detail) errMsg = errData.detail;
        } catch (e) {}
        this.showToast(errMsg, true);
        this.cancelPinClear();
      }
    } catch (e) {
      this.showToast("Error de conexión al validar permiso", true);
    }
  },

  // REDUCIR / CANCELAR ARTÍCULOS EXISTENTES
  openReduceItemsModal() {
    this.reduceSelectedIndex = (this.selectedTicketItemIndex >= 0) ? this.selectedTicketItemIndex : 0;
    this.renderReduceWhiteList();
    document.getElementById('modal-reduce-items').classList.add('active');
  },

  renderReduceWhiteList() {
    const list = document.getElementById('reduce-white-list');
    list.innerHTML = "";

    this.orderItems.forEach((oi, idx) => {
      const row = document.createElement('div');
      const isCanc = (oi.cancelled === true);
      row.className = `reduce-item-row ${idx === this.reduceSelectedIndex ? 'selected' : ''} ${isCanc ? 'cancelled' : ''}`;
      
      const sentPrefix = oi.is_existing ? '*' : '';
      const priceStr = `$${(oi.unit_price || 0).toFixed(2)}`;
      row.innerHTML = `
        <span>${oi.quantity} ${sentPrefix}${oi.name} ${isCanc ? '** CANCELADO **' : ''}</span>
        <span>${isCanc ? '$0.00' : priceStr}</span>
      `;
      row.onclick = () => {
        this.reduceSelectedIndex = idx;
        this.renderReduceWhiteList();
      };
      list.appendChild(row);
    });
  },

  reduceSelectedItemQty() {
    if (this.reduceSelectedIndex < 0 || !this.orderItems[this.reduceSelectedIndex]) return;
    const item = this.orderItems[this.reduceSelectedIndex];
    if (item.cancelled) return;

    // Solo pedir código si el producto YA fue comandado (tiene asterisco / is_existing)
    if (item.is_existing && !this.cancelAuthorizedEmployee) {
      this.openCancelPinModal('reduce');
      return;
    }

    if (item.quantity > 1) {
      item.quantity -= 1;
    } else {
      item.cancelled = true;
    }
    this.renderReduceWhiteList();
  },

  cancelSelectedLine() {
    if (this.reduceSelectedIndex < 0 || !this.orderItems[this.reduceSelectedIndex]) return;
    const item = this.orderItems[this.reduceSelectedIndex];
    if (item.cancelled) return;

    // Solo pedir código si el producto YA fue comandado (tiene asterisco / is_existing)
    if (item.is_existing && !this.cancelAuthorizedEmployee) {
      this.openCancelPinModal('cancel_line');
      return;
    }

    item.cancelled = true;
    this.renderReduceWhiteList();
  },

  reduceScrollUp() {
    if (this.reduceSelectedIndex > 0) {
      this.reduceSelectedIndex--;
      this.renderReduceWhiteList();
    }
  },

  reduceScrollDown() {
    if (this.reduceSelectedIndex < this.orderItems.length - 1) {
      this.reduceSelectedIndex++;
      this.renderReduceWhiteList();
    }
  },

  hasReduceChanges() {
    if (!this.reduceSnapshot) return false;
    for (let i = 0; i < this.orderItems.length; i++) {
      const orig = this.reduceSnapshot[i];
      const cur = this.orderItems[i];
      if (!orig) continue;
      if ((cur.cancelled === true) !== (orig.cancelled === true)) return true;
      if (Number(cur.quantity) !== Number(orig.quantity)) return true;
    }
    return false;
  },

  hasExistingReduceChanges() {
    if (!this.reduceSnapshot) return false;
    for (let i = 0; i < this.orderItems.length; i++) {
      const orig = this.reduceSnapshot[i];
      const cur = this.orderItems[i];
      if (!orig || !orig.is_existing) continue;
      if ((cur.cancelled === true) !== (orig.cancelled === true)) return true;
      if (Number(cur.quantity) !== Number(orig.quantity)) return true;
    }
    return false;
  },

  confirmReduceItems() {
    document.getElementById('modal-reduce-items').classList.remove('active');
    if (!this.hasReduceChanges()) {
      this.reduceSnapshot = null;
      return;
    }
    // Si solo se modificaron/eliminaron platos nuevos (sin asterisco / no comandados), aplicar directo sin pedir motivo ni pérdida
    if (!this.hasExistingReduceChanges()) {
      this.orderItems = this.orderItems.filter(it => !(!it.is_existing && it.cancelled));
      this.reduceSnapshot = null;
      this.selectedTicketItemIndex = -1;
      this.updateTicket();
      this.showToast("Artículos actualizados");
      return;
    }
    // Paso siguiente (para artículos ya comandados): Perdidas / No perdidas
    document.getElementById('modal-cancel-loss').classList.add('active');
  },

  cancelLossAbort() {
    document.getElementById('modal-cancel-loss').classList.remove('active');
    if (this.reduceSnapshot) {
      this.orderItems = JSON.parse(JSON.stringify(this.reduceSnapshot));
      this.reduceSnapshot = null;
      this.updateTicket();
    }
  },

  selectCancelLoss(isLoss) {
    this.cancelIsLoss = !!isLoss;
    document.getElementById('modal-cancel-loss').classList.remove('active');
    // Paso siguiente: Razón de la cancelación
    this.keyboardModalMode = 'cancel_reason';
    const badge = document.getElementById('aldelo-reason-badge');
    if (badge) badge.innerHTML = 'Razón de la<br>cancelación';
    const closeBtn = document.getElementById('aldelo-kbd-close-btn');
    if (closeBtn) closeBtn.style.display = 'none';
    const inp = document.getElementById('cancel-reason-input');
    if (inp) {
      inp.value = "";
      inp.placeholder = "Escriba la razón de la cancelación...";
    }
    this.reasonCapsLock = true;
    this.updateReasonKeyboardCapsUI();
    document.getElementById('modal-cancel-reason').classList.add('active');
    if (inp) {
      setTimeout(() => inp.focus(), 60);
    }
  },

  // --- NOMBRE DEL CLIENTE (TECLADO ALDELO) ---
  customerName: "",
  keyboardModalMode: "cancel_reason",

  updateCustomerNameDisplay() {
    const row = document.getElementById('ticket-customer-row');
    const title = document.getElementById('ticket-customer-title');
    if (!row || !title) return;
    const clean = (this.customerName || "").trim();
    if (clean) {
      title.textContent = `Cliente: ${clean}`;
      row.style.display = 'flex';
    } else {
      title.textContent = '';
      row.style.display = 'none';
    }
  },

  openCustomerNameModal() {
    this.keyboardModalMode = 'customer_name';
    const badge = document.getElementById('aldelo-reason-badge');
    if (badge) badge.innerHTML = 'Ingrese el nombre<br>del cliente';
    const closeBtn = document.getElementById('aldelo-kbd-close-btn');
    if (closeBtn) closeBtn.style.display = 'flex';
    const inp = document.getElementById('cancel-reason-input');
    if (inp) {
      inp.value = this.customerName || "";
      inp.placeholder = "Ingrese el nombre del cliente...";
    }
    this.reasonCapsLock = true;
    this.updateReasonKeyboardCapsUI();
    document.getElementById('modal-cancel-reason').classList.add('active');
    if (inp) {
      setTimeout(() => {
        inp.focus();
        inp.setSelectionRange(inp.value.length, inp.value.length);
      }, 60);
    }
  },

  updateReasonKeyboardCapsUI() {
    const capsBtn = document.getElementById('btn-reason-caps');
    if (capsBtn) {
      capsBtn.classList.toggle('caps-active', this.reasonCapsLock);
    }
    document.querySelectorAll('#modal-cancel-reason .aldelo-kbd-key[data-ch]').forEach(btn => {
      const ch = btn.getAttribute('data-ch');
      btn.textContent = this.reasonCapsLock ? ch.toUpperCase() : ch.toLowerCase();
    });
  },

  reasonToggleCaps() {
    this.reasonCapsLock = !this.reasonCapsLock;
    this.updateReasonKeyboardCapsUI();
  },

  reasonKey(ch) {
    const inp = document.getElementById('cancel-reason-input');
    if (!inp) return;
    const out = (ch.length === 1 && /[A-Za-z]/.test(ch))
      ? (this.reasonCapsLock ? ch.toUpperCase() : ch.toLowerCase())
      : ch;
    const start = inp.selectionStart != null ? inp.selectionStart : inp.value.length;
    const end = inp.selectionEnd != null ? inp.selectionEnd : inp.value.length;
    inp.value = inp.value.slice(0, start) + out + inp.value.slice(end);
    const pos = start + out.length;
    inp.focus();
    inp.setSelectionRange(pos, pos);
  },

  reasonBackspace() {
    const inp = document.getElementById('cancel-reason-input');
    if (!inp) return;
    const start = inp.selectionStart != null ? inp.selectionStart : inp.value.length;
    const end = inp.selectionEnd != null ? inp.selectionEnd : inp.value.length;
    if (start !== end) {
      inp.value = inp.value.slice(0, start) + inp.value.slice(end);
      inp.focus();
      inp.setSelectionRange(start, start);
    } else if (start > 0) {
      inp.value = inp.value.slice(0, start - 1) + inp.value.slice(end);
      inp.focus();
      inp.setSelectionRange(start - 1, start - 1);
    }
  },

  reasonClear() {
    const inp = document.getElementById('cancel-reason-input');
    if (!inp) return;
    inp.value = "";
    inp.focus();
  },

  reasonHome() {
    const inp = document.getElementById('cancel-reason-input');
    if (!inp) return;
    inp.focus();
    inp.setSelectionRange(0, 0);
  },

  reasonEnd() {
    const inp = document.getElementById('cancel-reason-input');
    if (!inp) return;
    const len = inp.value.length;
    inp.focus();
    inp.setSelectionRange(len, len);
  },

  reasonMove(delta) {
    const inp = document.getElementById('cancel-reason-input');
    if (!inp) return;
    const pos = Math.max(0, Math.min(inp.value.length, (inp.selectionStart || 0) + delta));
    inp.focus();
    inp.setSelectionRange(pos, pos);
  },

  reasonCancel() {
    document.getElementById('modal-cancel-reason').classList.remove('active');
    if (this.keyboardModalMode !== 'cancel_reason') {
      return;
    }
    if (this.reduceSnapshot) {
      this.orderItems = JSON.parse(JSON.stringify(this.reduceSnapshot));
      this.reduceSnapshot = null;
      this.updateTicket();
    }
    this.showToast("Cancelación anulada");
  },

  async reasonFinish() {
    const inp = document.getElementById('cancel-reason-input');
    const txt = inp ? inp.value.trim() : "";

    if (this.keyboardModalMode === 'manual_modifier' || this.keyboardModalMode === 'modifier_note') {
      document.getElementById('modal-cancel-reason').classList.remove('active');
      if (!txt) return;
      const item = this.orderItems[this.modSelItemIndex];
      if (item && !item.cancelled) {
        if (!Array.isArray(item.modifiers)) item.modifiers = [];
        const label = (this.keyboardModalMode === 'modifier_note') ? `NOTA: ${txt}` : txt;
        item.modifiers.push({ id: 0, name: label, cost: 0.0 });
        this.modSelAppliedIndex = item.modifiers.length - 1;
        this.modSelRenderOrderedItems();
        this.modSelRenderAppliedMods();
        this.updateTicket();
      }
      return;
    }

    if (this.keyboardModalMode === 'modbuilder_price') {
      document.getElementById('modal-cancel-reason').classList.remove('active');
      const parsed = parseFloat(txt.replace(',', '.'));
      if (isNaN(parsed) || parsed < 0) {
        this.showToast("Precio inválido", true);
        return;
      }
      if (this.modBuilderSelectedMods[this.modBuilderSelectedRowIdx]) {
        this.modBuilderSelectedMods[this.modBuilderSelectedRowIdx].cost = Number(parsed.toFixed(2));
        this.renderModBuilder();
        this.showToast(`Precio actualizado a $${parsed.toFixed(2)}`);
      }
      return;
    }

    if (this.keyboardModalMode === 'modifier_price') {
      document.getElementById('modal-cancel-reason').classList.remove('active');
      const parsed = parseFloat(txt.replace(',', '.'));
      if (isNaN(parsed) || parsed < 0) {
        this.showToast("Precio inválido", true);
        return;
      }
      const item = this.orderItems[this.modSelItemIndex];
      if (item && item.modifiers && item.modifiers[this.modSelAppliedIndex]) {
        item.modifiers[this.modSelAppliedIndex].cost = Number(parsed.toFixed(2));
        this.modSelRenderOrderedItems();
        this.modSelRenderAppliedMods();
        this.updateTicket();
        this.showToast(`Precio actualizado a $${parsed.toFixed(2)}`);
      }
      return;
    }

    if (this.keyboardModalMode === 'customer_name') {
      document.getElementById('modal-cancel-reason').classList.remove('active');
      this.customerName = txt;
      this.updateCustomerNameDisplay();
      if (this.currentOrderId) {
        try {
          const res = await fetch(`/api/orders/${this.currentOrderId}/customer-name`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ customer_name: txt })
          });
          if (!res.ok) throw new Error("No se pudo guardar el nombre del cliente");
          this.showToast(txt ? `Cliente: ${txt}` : "Nombre de cliente eliminado");
        } catch (e) {
          this.showToast(e.message, true);
        }
      } else {
        this.showToast(txt ? `Cliente: ${txt}` : "Nombre de cliente limpiado");
      }
      return;
    }

    if (!txt) {
      this.showToast("Ingrese la razón de la cancelación", true);
      if (inp) inp.focus();
      return;
    }
    this.cancelReason = txt;
    document.getElementById('modal-cancel-reason').classList.remove('active');
    // Paso final: Notificar impresión a cocina/bar
    document.getElementById('modal-notify-print').classList.add('active');
  },

  async finalizeItemCancel(notifyKitchen) {
    document.getElementById('modal-notify-print').classList.remove('active');

    const snapshot = this.reduceSnapshot || [];
    const newlyCancelledTxs = [];
    const reducedItemsPayload = [];
    const kitchenCancelledItems = [];

    this.orderItems.forEach((cur, idx) => {
      const orig = snapshot[idx];
      if (!orig || !orig.is_existing) return;
      const wasCancelled = (orig.cancelled === true);
      const isNowCancelled = (cur.cancelled === true);

      if (!wasCancelled && isNowCancelled) {
        if (cur.tx_id) {
          newlyCancelledTxs.push(cur.tx_id);
        }
        kitchenCancelledItems.push({ name: cur.name, quantity: orig.quantity || 1 });
      } else if (!isNowCancelled && Number(cur.quantity) < Number(orig.quantity)) {
        const diff = Number(orig.quantity) - Number(cur.quantity);
        if (cur.tx_id) {
          reducedItemsPayload.push({ tx_id: cur.tx_id, new_qty: Number(cur.quantity) });
        }
        kitchenCancelledItems.push({ name: cur.name, quantity: diff });
      }
    });

    // Eliminar de la lista local los artículos nuevos (no comandados) que hayan sido cancelados
    this.orderItems = this.orderItems.filter(it => !(!it.is_existing && it.cancelled));

    // Si la orden ya está grabada en la base de datos de Aldelo
    if (this.currentOrderId && (newlyCancelledTxs.length > 0 || reducedItemsPayload.length > 0)) {
      try {
        const res = await fetch(`/api/orders/${this.currentOrderId}/void-items`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            transaction_ids: newlyCancelledTxs,
            reduced_items: reducedItemsPayload,
            items: kitchenCancelledItems,
            notify_kitchen: notifyKitchen,
            table_num: String(this.selectedTable.number || this.selectedTable.id),
            waiter_name: this.currentWaiter ? this.currentWaiter.name : "Mesero",
            employee_id: this.cancelAuthorizedEmployee ? this.cancelAuthorizedEmployee.id : (this.currentWaiter ? this.currentWaiter.id : 1),
            is_loss: this.cancelIsLoss,
            reason: this.cancelReason
          })
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          this.orderItems = JSON.parse(JSON.stringify(snapshot));
          this.reduceSnapshot = null;
          this.cancelAuthorizedEmployee = null;
          this.pendingCancelAction = null;
          this.updateTicket();
          this.showToast(err.detail || "No se pudo registrar la cancelación en la base de datos", true);
          return;
        }
      } catch (e) {
        console.error("Error voiding in DB:", e);
        this.orderItems = JSON.parse(JSON.stringify(snapshot));
        this.reduceSnapshot = null;
        this.cancelAuthorizedEmployee = null;
        this.pendingCancelAction = null;
        this.updateTicket();
        this.showToast("Error de conexión al registrar la cancelación", true);
        return;
      }
    } else if (!this.currentOrderId) {
      // Si son platos aún no enviados, eliminar los marcados como cancelados de la lista local
      this.orderItems = this.orderItems.filter(it => !it.cancelled);
    }

    this.reduceSnapshot = null;
    this.cancelAuthorizedEmployee = null;
    this.pendingCancelAction = null;
    this.updateTicket();
    const lossText = this.cancelIsLoss ? "Pérdida" : "No pérdidas";
    this.showToast(`Cancelación registrada (${lossText})`);
  },

  cancelCurrentOrder() {
    this.orderItems = [];
    this.currentWaiter = null;
    this.setPendingQuantity(1);
    this.showScreen('screen-home');
  },

  promptChangeGuests() {
    this.isEditingExistingOrderGuests = true;
    document.getElementById('guests-display').textContent = String(this.guestCount || 1);
    const backBtn = document.getElementById('btn-guests-back');
    if (backBtn) backBtn.textContent = 'Volver a la Orden';
    this.showScreen('screen-guests');
  },

  // --- SUBMIT TO KITCHEN / LISTO & CADENA ---
  async submitOrderToKitchen(isChain = false) {
    if (this._isSubmittingOrder) return;

    if (this.orderItems.length === 0) {
      this.showToast("Comanda vacía: agregue platos", true);
      return;
    }

    // Protección contra borradores zombi (ej. tablet bloqueada por horas y tocada más tarde)
    if (this.draftCreatedAt > 0 && (Date.now() - this.draftCreatedAt) > 25 * 60 * 1000) {
      this.resetDraftOrder();
      this.orderItems = [];
      this.currentOrderId = null;
      this.currentWaiter = null;
      this.showScreen('screen-home');
      this.showToast("Este borrador tenía más de 25 min y fue descartado para evitar duplicados.", true);
      return;
    }

    this._isSubmittingOrder = true;
    const btn = document.getElementById('btn-submit-order');
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Enviando...";
    }

    const idemKey = this.ensureDraftOrderKey();

    try {
      if (this.currentOrderId) {
        // Editando orden existente: verificar si hay platos nuevos agregados
        const newItems = this.orderItems.filter(it => !it.is_existing && !it.cancelled);
        if (newItems.length > 0) {
          const payload = {
            order_id: this.currentOrderId,
            table_id: this.selectedTable.id,
            employee_id: this.currentWaiter ? this.currentWaiter.id : 5,
            guests: this.guestCount,
            items: newItems
          };

          const res = await fetch('/api/orders', {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              'X-Idempotency-Key': idemKey
            },
            body: JSON.stringify(payload)
          });

          if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Error al actualizar la orden");
          }

          this.resetDraftOrder();
          if (isChain) {
            this.showToast("¡Platos adicionales enviados a cocina!");
            await this.openExistingOrder(this.currentOrderId);
          } else {
            this.showToast(`Comanda #${this.currentOrderId} actualizada y enviada a cocina`);
            this.orderItems = [];
            this.currentOrderId = null;
            this.currentWaiter = null;
            this.showScreen('screen-home');
          }
        } else {
          this.resetDraftOrder();
          this.showToast(`Orden #${this.currentOrderId} guardada`);
          this.orderItems = [];
          this.currentOrderId = null;
          this.currentWaiter = null;
          this.showScreen('screen-home');
        }
      } else {
        // Nueva orden desde cero (filtrar ítems cancelados)
        const activeNewItems = this.orderItems.filter(it => !it.cancelled);
        if (activeNewItems.length === 0) {
          this.showToast("Comanda vacía: agregue platos", true);
          return;
        }
        const payload = {
          table_id: this.selectedTable.id,
          employee_id: this.currentWaiter ? this.currentWaiter.id : 5,
          guests: this.guestCount,
          customer_name: this.customerName || null,
          order_discount_id: this.orderDiscount ? this.orderDiscount.id : null,
          cash_discount_amount: (this.cashDiscountAmount && this.cashDiscountAmount > 0) ? Number(this.cashDiscountAmount) : null,
          items: activeNewItems
        };

        const res = await fetch('/api/orders', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-Idempotency-Key': idemKey
          },
          body: JSON.stringify(payload)
        });

        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || "Error al enviar la comanda");
        }

        const result = await res.json();
        this.resetDraftOrder();
        this.orderDiscount = null;
        this.cashDiscountAmount = 0;

        if (isChain) {
          this.showToast(`¡Comanda #${result.order_id} enviada a cocina! Continúe agregando platos.`);
          this.currentOrderId = result.order_id;
          await this.openExistingOrder(result.order_id);
        } else {
          this.showToast(`Comanda #${result.order_id} enviada (Mesa ${this.selectedTable.number})`);
          this.orderItems = [];
          this.currentWaiter = null;
          this.showScreen('screen-home');
        }
      }
    } catch (e) {
      const msg = (e && e.name === 'AbortError')
        ? 'Señal lenta: toque Listo nuevamente (protegido contra duplicados)'
        : (e.message || 'Error de conexión al enviar la comanda');
      this.showToast(msg, true);
    } finally {
      this._isSubmittingOrder = false;
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Listo";
      }
    }
  },

  toggleFullscreen() {
    if (!document.fullscreenElement && !document.webkitFullscreenElement) {
      const docEl = document.documentElement;
      if (docEl.requestFullscreen) {
        docEl.requestFullscreen();
      } else if (docEl.webkitRequestFullscreen) {
        docEl.webkitRequestFullscreen();
      } else if (docEl.msRequestFullscreen) {
        docEl.msRequestFullscreen();
      }
    } else {
      if (document.exitFullscreen) {
        document.exitFullscreen();
      } else if (document.webkitExitFullscreen) {
        document.webkitExitFullscreen();
      } else if (document.msExitFullscreen) {
        document.msExitFullscreen();
      }
    }
  },

  deferredPwaPrompt: null,

  installPWA() {
    if (this.deferredPwaPrompt) {
      this.deferredPwaPrompt.prompt();
      this.deferredPwaPrompt.userChoice.then((choiceResult) => {
        if (choiceResult.outcome === 'accepted') {
          this.showToast("Instalando POS T...");
        }
        this.deferredPwaPrompt = null;
        const btn = document.getElementById('btn-install-pwa');
        if (btn) btn.style.display = 'none';
      });
    } else {
      this.showToast("Pulsa el menú ⋮ y elige 'Agregar a pantalla principal' / 'Instalar'");
    }
  }
};

window.addEventListener('DOMContentLoaded', () => {
  app.init();
});

// Registrar Service Worker para PWA
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js')
      .then(reg => console.log('Aldelo POS Service Worker activo:', reg.scope))
      .catch(err => console.log('Service Worker no activo:', err));
  });
}

// Activar pantalla completa automáticamente al primer toque del mesero (sin botones confusos)
let hasRequestedFs = false;
function triggerAutoFullscreen() {
  if (hasRequestedFs) return;
  if (!document.fullscreenElement && !document.webkitFullscreenElement) {
    const docEl = document.documentElement;
    const req = docEl.requestFullscreen || docEl.webkitRequestFullscreen || docEl.msRequestFullscreen;
    if (req) {
      req.call(docEl)
        .then(() => { hasRequestedFs = true; })
        .catch(() => {});
    }
  }
}
window.addEventListener('click', triggerAutoFullscreen, { passive: true });
window.addEventListener('touchstart', triggerAutoFullscreen, { passive: true });

// Capturar evento de instalación PWA en Chrome / Android
window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  app.deferredPwaPrompt = e;
});

window.addEventListener('resize', () => {
  if (app.activeScreenId === 'screen-order' && app.activeMenuGroupId) {
    app.loadMenuGroups();
    app.loadMenuItems(app.activeMenuGroupId);
  }
});

window.addEventListener('orientationchange', () => {
  setTimeout(() => {
    if (app.activeScreenId === 'screen-order' && app.activeMenuGroupId) {
      app.loadMenuGroups();
      app.loadMenuItems(app.activeMenuGroupId);
    }
  }, 150);
});
