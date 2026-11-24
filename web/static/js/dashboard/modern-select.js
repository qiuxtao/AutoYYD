        class ModernSelect {
            static instances = new Map();
            
            constructor(containerId, options = {}) {
                this.container = document.getElementById(containerId);
                this.originalSelect = options.originalSelect; // 原始隐藏的选择框
                this.data = options.data || []; // [{id, name}, ...]
                this.placeholder = options.placeholder || '请搜索...';
                this.enableIndex = options.enableIndex || false;
                
                // 新增选项：控制搜索框和移动端全屏
                this.enableSearch = options.enableSearch !== undefined ? options.enableSearch : true;
                this.fullScreenMobile = options.fullScreenMobile !== undefined ? options.fullScreenMobile : true;
                this.desktopModal = options.desktopModal !== undefined ? options.desktopModal : false;
                this.enableSort = options.enableSort !== undefined ? options.enableSort : true;

                this.onSelect = options.onSelect || (() => {});
                this.selectedValue = options.value || '';
                
                this.filteredData = [...this.data];
                this.isOpen = false;
                this.pointerStartedInside = false;
                
                // 拼音首字母边界
                this.pinyinBounds = {
                    'A': '阿', 'B': '八', 'C': '嚓', 'D': '哒', 'E': '妸', 'F': '发', 'G': '旮',
                    'H': '铪', 'I': '丌', 'J': '丌', 'K': '咔', 'L': '垃', 'M': '嘸', 'N': '拿', 'O': '讴',
                    'P': '趴', 'Q': '七', 'R': '呥', 'S': '仨', 'T': '他', 'U': '屲', 'V': '屲', 'W': '屲', 'X': '夕',
                    'Y': '丫', 'Z': '帀'
                };
                this.letters = Object.keys(this.pinyinBounds);
                this.lastTouchLetter = null;

                this.init();
                ModernSelect.instances.set(containerId, this);
            }

            getLetter(str) {
                if (!str) return '#';
                const char = str.charAt(0);
                if (/[a-zA-Z]/.test(char)) return char.toUpperCase();
                
                let lastLetter = '#';
                for (const [letter, bound] of Object.entries(this.pinyinBounds)) {
                    if (char.localeCompare(bound, 'zh-Hans-CN') >= 0) {
                        lastLetter = letter;
                    } else {
                        break;
                    }
                }
                return lastLetter;
            }

            init() {
                // 排序数据（仅当 enableSort 为 true 时执行排序，并使用拷贝避免副作用）
                if (this.enableSort) {
                    const collator = new Intl.Collator('zh-Hans-CN', { numeric: true, sensitivity: 'base' });
                    this.data = [...this.data].sort((a, b) => collator.compare(a.name, b.name));
                }
                this.filteredData = [...this.data];

                this.render();
                this.bindEvents();
            }

            render() {
                const selectedItem = this.data.find(d => String(d.id) === String(this.selectedValue));
                const displayText = selectedItem ? selectedItem.name : this.placeholder;

                this.container.classList.add('select-search-container');
                if (this.fullScreenMobile) {
                    this.container.classList.add('mobile-fullscreen');
                } else {
                    this.container.classList.remove('mobile-fullscreen');
                }

                this.container.innerHTML = `
                    <div class="select-search-trigger"><span class="select-search-value">${displayText}</span></div>
                    <div class="select-search-dropdown">
                        ${this.enableSearch ? `
                        <div class="select-search-filter">
                            <div class="select-search-close-mobile" style="display:none;">&larr;</div>
                            <input type="text" class="select-search-input" placeholder="输入关键字查找..." autocomplete="off" spellcheck="false">
                        </div>
                        ` : ''}
                        ${this.enableIndex ? `<div class="select-search-index-bar">${this.letters.map(l => `<span class="index-letter" data-letter="${l}">${l}</span>`).join('')}</div>` : ''}
                        <div class="select-search-options">
                            <div class="options-list"></div>
                        </div>
                        <div class="select-search-touch-indicator"></div>
                    </div>
                `;
                this.renderOptions();
            }

            renderOptions() {
                const root = this._getDropdownRoot();
                const list = root.querySelector('.options-list');
                if (this.filteredData.length === 0) {
                    list.innerHTML = '<div class="select-search-no-results">未找到相关结果</div>';
                    return;
                }

                let html = '';
                let lastGroup = null;

                this.filteredData.forEach(item => {
                    if (this.enableIndex) {
                        const group = this.getLetter(item.name);
                        if (group !== lastGroup) {
                            html += `<div class="select-search-group-title" id="group-${this.container.id}-${group}">${group}</div>`;
                            lastGroup = group;
                        }
                    }
                    
                    const isSelected = String(item.id) === String(this.selectedValue);
                    html += `
                        <div class="select-search-option ${isSelected ? 'selected' : ''}" data-id="${item.id}" data-name="${item.name}">
                            ${item.name}
                        </div>
                    `;
                });
                list.innerHTML = html;
            }

            bindEvents() {
                const trigger = this.container.querySelector('.select-search-trigger');
                const filterInput = this.container.querySelector('.select-search-input');
                const optionsList = this.container.querySelector('.options-list');

                const dropdown = this.container.querySelector('.select-search-dropdown');
                dropdown.onclick = (e) => e.stopPropagation();

                trigger.onclick = (e) => {
                    e.stopPropagation();
                    this.toggle();
                };

                const closeBtn = this.container.querySelector('.select-search-close-mobile');
                if (closeBtn) {
                    closeBtn.onclick = (e) => {
                        e.stopPropagation();
                        this.close();
                    };
                }

                if (filterInput) {
                    filterInput.onclick = (e) => e.stopPropagation();
                    filterInput.oninput = (e) => {
                        const val = e.target.value.toLowerCase().trim();
                        this.filteredData = this.data.filter(d => d.name.toLowerCase().includes(val));
                        this.renderOptions();
                    };
                }

                optionsList.onclick = (e) => {
                    const option = e.target.closest('.select-search-option');
                    if (option) {
                        this.select(option.dataset.id, option.dataset.name);
                    }
                };

                if (this.enableIndex) {
                    const indexBar = this.container.querySelector('.select-search-index-bar');
                    if (indexBar) {
                        const handlePointer = (e) => {
                            // 对于移动事件，只有按下时才触发响应
                            if (e.type === 'pointermove' && e.buttons !== 1) return;
                            
                            e.preventDefault();
                            e.stopPropagation();

                            const rect = indexBar.getBoundingClientRect();
                            const y = e.clientY - rect.top;
                            const percent = Math.min(1, Math.max(0, y / rect.height));
                            // 确保索引在安全范围内
                            const safeIndex = Math.min(this.letters.length - 1, Math.floor(percent * this.letters.length));
                            const letter = this.letters[safeIndex];

                            if (letter && letter !== this.lastTouchLetter) {
                                this.lastTouchLetter = letter;
                                this.scrollToLetter(letter);
                            }
                        };

                        indexBar.addEventListener('pointerdown', (e) => {
                            // 捕获指针，即使滑出元素外界也能收到事件
                            try { indexBar.setPointerCapture(e.pointerId); } catch(err) {}
                            handlePointer(e);
                        });

                        indexBar.addEventListener('pointermove', handlePointer);

                        const handlePointerEnd = (e) => {
                            try { indexBar.releasePointerCapture(e.pointerId); } catch(err) {}
                            const root = this._getDropdownRoot();
                            const indicator = root.querySelector('.select-search-touch-indicator');
                            if (indicator) indicator.style.display = 'none';
                            this.lastTouchLetter = null;
                        };

                        indexBar.addEventListener('pointerup', handlePointerEnd);
                        indexBar.addEventListener('pointercancel', handlePointerEnd);
                        
                        // 防御性组织原生touch影响
                        indexBar.addEventListener('touchstart', e => e.preventDefault(), { passive: false });
                    }
                }

                document.addEventListener('pointerdown', e => {
                    this.pointerStartedInside = this._containsTarget(e.target);
                }, true);

                document.addEventListener('click', e => {
                    if (!this.isOpen) {
                        this.pointerStartedInside = false;
                        return;
                    }

                    const clickedInside = this._containsTarget(e.target);
                    if (!clickedInside && !this.pointerStartedInside) {
                        this.close();
                    }
                    this.pointerStartedInside = false;
                });
            }

            toggle() {
                if (this.isOpen) this.close();
                else this.open();
            }

            open() {
                // 关闭其他实例
                ModernSelect.instances.forEach(ins => { if (ins !== this) ins.close(); });
                
                this.isOpen = true;
                this.container.classList.add('active');

                const isMobile = window.innerWidth <= 768;
                const isFS = (this.fullScreenMobile && isMobile);
                const isDModal = (this.desktopModal && !isMobile);

                // 模态框或全屏模式：将下拉面板移到 body
                if (isFS || isDModal) {
                    const dropdown = this.container.querySelector('.select-search-dropdown');
                    if (dropdown) {
                        this._dropdownOriginalParent = dropdown.parentNode;
                        this._dropdownEl = dropdown;
                        document.body.appendChild(dropdown);

                        // 显示遮罩层
                        this._overlay = document.querySelector('.select-search-overlay');
                        if (!this._overlay) {
                            this._overlay = document.createElement('div');
                            this._overlay.className = 'select-search-overlay';
                            document.body.appendChild(this._overlay);
                        }
                        this._overlay.classList.add('active');

                        if (isFS) {
                            // 移动端全屏样式
                            dropdown.style.cssText = `
                                display:flex; position:fixed; top:0; left:0;
                                width:100vw; height:100vh; max-height:100vh;
                                z-index:9999; border-radius:0; border:none;
                                overflow:hidden; flex-direction:column;
                                background:#1e293b;
                                overscroll-behavior:none;
                                visibility: visible;
                            `;
                        } else {
                            // 桌面端模态框样式
                            dropdown.classList.add('desktop-modal');
                            dropdown.style.display = 'flex';
                            // 注意：desktop-modal 样式中定义了 visibility: hidden
                        }

                        // 插入顶部标题栏（全屏或模态框均需要）
                        let header = dropdown.querySelector('.fs-header');
                        if (!header) {
                            header = document.createElement('div');
                            header.className = 'fs-header';
                            header.style.cssText = `
                                display:flex; align-items:center; justify-content:space-between;
                                padding:14px 16px; flex-shrink:0;
                                border-bottom:1px solid rgba(255,255,255,0.1);
                            `;
                            header.innerHTML = `
                                <span style="width:28px;"></span>
                                <span style="color:#fff;font-size:16px;font-weight:600;">${isMobile ? "选择学校" : "检索学校"}</span>
                                <span class="fs-cancel" style="display:flex;align-items:center;justify-content:center;width:28px;height:28px;border-radius:50%;background:rgba(255,255,255,0.08);color:var(--danger);cursor:pointer;transition:all 0.2s;flex-shrink:0;">
                                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>
                                </span>
                            `;
                            dropdown.insertBefore(header, dropdown.firstChild);
                            header.querySelector('.fs-cancel').onclick = (e) => {
                                e.stopPropagation();
                                this.close();
                            };
                        }

                        // 隐藏旧的移动端搜索栏关闭按钮
                        const oldCloseBtn = dropdown.querySelector('.select-search-close-mobile');
                        if (oldCloseBtn) oldCloseBtn.style.display = 'none';

                        // 延迟计算以确保 offsetHeight 已就绪
                        setTimeout(() => {
                            const header = dropdown.querySelector('.fs-header');
                            const filter = dropdown.querySelector('.select-search-filter');
                            const opts = dropdown.querySelector('.select-search-options');
                            const idxBar = dropdown.querySelector('.select-search-index-bar');
                            
                            const hHeight = header ? header.offsetHeight : 53;
                            const fHeight = filter ? filter.offsetHeight : 52;
                            const totalTop = hHeight + fHeight;

                            if (opts) {
                                opts.style.maxHeight = `calc(${isFS ? '100vh' : '750px'} - ${totalTop}px)`;
                                opts.style.paddingRight = '44px';
                                opts.style.overflowX = 'hidden';
                                opts.style.flexGrow = '1';
                                opts.style.overflowY = 'auto';
                                opts.style.scrollbarWidth = 'none';
                                opts.style.msOverflowStyle = 'none';
                                opts.style.overscrollBehavior = 'contain';
                            }
                            
                            if (idxBar) {
                                idxBar.style.position = 'absolute';
                                idxBar.style.top = `${totalTop}px`;
                                idxBar.style.right = '0';
                                idxBar.style.bottom = '0';
                                idxBar.style.width = '36px';
                                idxBar.style.display = 'flex';
                                idxBar.style.flexDirection = 'column';
                                idxBar.style.justifyContent = 'space-between';
                                idxBar.style.alignItems = 'center';
                                idxBar.style.padding = '4px 0';
                                idxBar.style.zIndex = '20';
                                idxBar.style.touchAction = 'none';
                                idxBar.style.userSelect = 'none';
                                idxBar.style.background = 'rgba(255,255,255,0.02)';
                                idxBar.style.borderRadius = '0';
                            }
                            
                            // 样式应用并计算完成后，再使桌面弹窗可见
                            if (isDModal) {
                                dropdown.style.visibility = 'visible';
                            }
                        }, 10);
                        this._movedToBody = true;
                        if (typeof lockBodyScroll === 'function') lockBodyScroll(); /* 防止选择学校时背景穿透 */
                    }
                }

                if (this.enableSearch) {
                    const input = (this._movedToBody ? document.body : this.container).querySelector('.select-search-input');
                    if (input) setTimeout(() => input.focus(), 100);
                }
            }

            close() {
                this.isOpen = false;
                this.container.classList.remove('active');

                // 将下拉面板移回原始容器
                if (this._movedToBody && this._dropdownEl) {
                    // 隐藏遮罩层
                    if (this._overlay) this._overlay.classList.remove('active');

                    // 清除所有内联样式（下拉面板 + 子元素）
                    this._dropdownEl.style.cssText = '';
                    this._dropdownEl.classList.remove('desktop-modal');
                    
                    const opts = this._dropdownEl.querySelector('.select-search-options');
                    if (opts) opts.style.cssText = '';
                    const idxBar = this._dropdownEl.querySelector('.select-search-index-bar');
                    if (idxBar) idxBar.style.cssText = '';
                    // 移除全屏标题栏
                    const fsHeader = this._dropdownEl.querySelector('.fs-header');
                    if (fsHeader) fsHeader.remove();
                    // 重置搜索
                    const searchInput = this._dropdownEl.querySelector('.select-search-input');
                    if (searchInput) {
                        searchInput.value = '';
                        this.filteredData = [...this.data];
                        this.renderOptions();
                    }
                    if (this._dropdownOriginalParent) {
                        this._dropdownOriginalParent.appendChild(this._dropdownEl);
                    }
                    this._movedToBody = false;
                    /* 检查是否还有其他模态窗口，如果没有则恢复滚动 */
                    if (!document.querySelector('.select-search-mobile-overlay.active') && 
                        !document.querySelector('.modal-overlay.active')) {
                        if (typeof unlockBodyScroll === 'function') unlockBodyScroll();
                    }
                }
            }

            // 辅助方法：获取当前下拉面板的根节点（可能在 container 或 body 上）
            _getDropdownRoot() {
                if (this._movedToBody && this._dropdownEl) {
                    return this._dropdownEl;
                }
                return this.container;
            }

            _containsTarget(target) {
                return Boolean(
                    this.container.contains(target) ||
                    (this._dropdownEl && this._dropdownEl.contains(target))
                );
            }

            scrollToLetter(letter) {
                const root = this._getDropdownRoot();
                let targetEl = root.querySelector(`#group-${this.container.id}-${letter}`);
                
                if (!targetEl) {
                    // 如果当前字母没有对应的学校分组，则向前寻找最近的分组（类似 iOS 通讯录行为）
                    const letterIndex = this.letters.indexOf(letter);
                    for (let i = letterIndex - 1; i >= 0; i--) {
                        targetEl = root.querySelector(`#group-${this.container.id}-${this.letters[i]}`);
                        if (targetEl) break;
                    }
                    if (!targetEl) {
                        // 如果前面没有，再向后找
                        for (let i = letterIndex + 1; i < this.letters.length; i++) {
                            targetEl = this.container.querySelector(`#group-${this.container.id}-${this.letters[i]}`);
                            if (targetEl) break;
                        }
                    }
                }

                if (targetEl) {
                    targetEl.scrollIntoView({ behavior: 'auto', block: 'start' });
                }
                
                // 气泡提示始终显示用户实际触碰的字母，提供确实的反馈
                const indicator = root.querySelector('.select-search-touch-indicator');
                if (indicator) {
                    indicator.innerText = letter;
                    indicator.style.display = 'flex';
                }
            }

            select(id, name) {
                this.selectedValue = id;
                this.container.querySelector('.select-search-value').innerText = name;
                if (this.originalSelect) {
                    this.originalSelect.value = id;
                    this.originalSelect.dispatchEvent(new Event('change'));
                }
                this.onSelect(id, name);
                this.close();
                this.renderOptions(); // 更新选中状态
            }

            setValue(id) {
                const item = this.data.find(d => String(d.id) === String(id));
                if (item) {
                    this.select(id, item.name);
                } else {
                    this.selectedValue = '';
                    this.container.querySelector('.select-search-value').innerText = this.placeholder;
                }
            }
        }
