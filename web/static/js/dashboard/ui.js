        function showToast(message, type = 'info') {
            const container = document.getElementById('toastContainer');
            if (!container) return;
            const toast = document.createElement('div');
            toast.style.cssText = `
                padding: 12px 20px;
                border-radius: 10px;
                background: rgba(30, 41, 59, 0.9);
                backdrop-filter: blur(8px);
                border: 1px solid rgba(255, 255, 255, 0.1);
                color: white;
                font-size: 14px;
                box-shadow: 0 10px 15px -3px rgba(0, 0, 0, 0.1);
                display: flex;
                align-items: center;
                gap: 10px;
                transform: translateX(110%);
                transition: all 0.4s cubic-bezier(0.175, 0.885, 0.32, 1.275);
            `;
            
            let icon = '<i class="fas fa-info-circle" style="color: var(--primary);"></i>';
            if (type === 'success') {
                icon = '<i class="fas fa-check-circle" style="color: var(--success);"></i>';
                toast.style.borderLeft = '4px solid var(--success)';
            } else if (type === 'error') {
                icon = '<i class="fas fa-exclamation-circle" style="color: var(--danger);"></i>';
                toast.style.borderLeft = '4px solid var(--danger)';
            }

            toast.innerHTML = `${icon} <span>${message}</span>`;
            container.appendChild(toast);

            setTimeout(() => toast.style.transform = 'translateX(0)', 10);

            setTimeout(() => {
                toast.style.opacity = '0';
                toast.style.transform = 'translateX(110%)';
                setTimeout(() => toast.remove(), 400);
            }, 3500);
        }
        let savedScrollPosition = 0;
        function lockBodyScroll() {
            // 防止重复锁定
            if (document.body.style.position === 'fixed') return;
            savedScrollPosition = window.pageYOffset || document.documentElement.scrollTop;
            document.body.style.position = 'fixed';
            document.body.style.top = `-${savedScrollPosition}px`;
            document.body.style.width = '100%';
        }
        function unlockBodyScroll() {
            if (document.body.style.position !== 'fixed') return;
            document.body.style.position = '';
            document.body.style.top = '';
            document.body.style.width = '';
            window.scrollTo(0, savedScrollPosition);
        }

        function openModal(id) {
            document.getElementById(id).classList.add('active');
            lockBodyScroll(); /* 真正的移动端背景防穿透 */
        }

        function showAlert(message, title = '提示') {
            document.getElementById('alertTitle').innerText = title;
            document.getElementById('alertMessage').innerText = message;
            openModal('alertModal');
        }

        function showConfirmModal(title, message, onConfirm) {
            const tEl = document.getElementById('confirmTitle');
            const mEl = document.getElementById('confirmMessage');
            if (tEl) tEl.innerText = title;
            if (mEl) mEl.innerText = message;

            const confirmBtn = document.getElementById('confirmBtn');
            if (confirmBtn) {
                const newConfirmBtn = confirmBtn.cloneNode(true);
                confirmBtn.parentNode.replaceChild(newConfirmBtn, confirmBtn);

                newConfirmBtn.onclick = () => {
                    onConfirm();
                    closeModal('confirmModal');
                };
            }
            openModal('confirmModal');
        }

        function showInputModal(title, label, defaultValue, onConfirm) {
            const tEl = document.getElementById('inputModalTitle');
            const lEl = document.getElementById('inputModalLabel');
            if (tEl) tEl.innerText = title;
            if (lEl) lEl.innerText = label;
            
            const field = document.getElementById('inputModalField');
            if (field) {
                field.value = defaultValue || '';
            }

            const confirmBtn = document.getElementById('inputModalConfirmBtn');
            if (confirmBtn) {
                const newConfirmBtn = confirmBtn.cloneNode(true);
                confirmBtn.parentNode.replaceChild(newConfirmBtn, confirmBtn);
                newConfirmBtn.onclick = () => {
                    const value = field.value.trim();
                    if (value) {
                        onConfirm(value);
                        closeModal('inputModal');
                    } else {
                        showToast('输入不能为空', 'error');
                    }
                };
            }
            openModal('inputModal');
            setTimeout(() => field && field.focus(), 100);
        }

        function editSchedule(scheduleId, targetTime, routeType, randomDelay) {
            document.getElementById('edit_sched_id').value = scheduleId;
            document.getElementById('edit_sched_time').value = targetTime;
            document.getElementById('edit_sched_route').value = routeType;
            document.getElementById('edit_sched_delay').value = randomDelay || 0;
            openModal('editScheduleModal');
        }
        function closeModal(id) {
            document.getElementById(id).classList.remove('active');
            /* 检查是否还有其他活动模态框，如果没有则恢复 body 滚动 */
            if (!document.querySelector('.modal-overlay.active')) {
                unlockBodyScroll();
            }
            // Reset validation messages
            if (id === 'addUserModal') document.getElementById('add_validation_msg').innerHTML = '';
            if (id === 'editUserModal') document.getElementById('edit_validation_msg').innerHTML = '';
            
            if (id === 'historyModal') {
                if (window._cloudPreviewModalMap) {
                    window._cloudPreviewModalMap.remove();
                    window._cloudPreviewModalMap = null;
                }
            } else if (id === 'localHistoryModal') {
                const btn = document.getElementById('exportLocalHistoryBtn');
                if (btn) btn.style.display = 'none';
                const clearBtn = document.getElementById('clearLocalHistoryBtn');
                if (clearBtn) clearBtn.style.display = 'none';
                window.currentLocalLogs = null;
                window.currentViewingUserId = null;
            }
        }

        async function clearSystemLogs() {
            showConfirmModal('确认清空日志', '确定要清空所有系统运行日志吗？此操作不可恢复。', async () => {
                try {
                    const res = await fetch('/api/logs/clear', {method: 'POST'});
                    const result = await res.json();
                    if(result.success) {
                        showToast('系统日志已清理完毕', 'success');
                        const contentEl = document.getElementById("logContent");
                        if (contentEl) contentEl.textContent = "系统运行日志已清空";
                        fetchLogs();
                    } else {
                        showToast('清理失败: ' + result.message, 'error');
                    }
                } catch (err) {
                    showToast('网络错误: ' + err.message, 'error');
                }
            });
        }

        async function clearLocalHistory() {
            if(!window.currentViewingUserId) return;
            showConfirmModal('确认清空日志', '确定要清空该账户的本地运行日志吗？此操作不可恢复。', async () => {
                try {
                    const res = await fetch(`/api/users/${window.currentViewingUserId}/logs/clear`, {method: 'POST'});
                    const result = await res.json();
                    if(result.success) {
                        showToast('用户运行日志已清理完毕', 'success');
                        const tbody = document.getElementById('localHistoryTableBody');
                        if (tbody) tbody.innerHTML = '<tr><td colspan="3" style="text-align:center;">本地运行历史已清空</td></tr>';
                    } else {
                        showToast('清理失败: ' + result.message, 'error');
                    }
                } catch (err) {
                    showToast('网络错误: ' + err.message, 'error');
                }
            });
        }

        let modalPointerStartedOnOverlay = false;

        document.addEventListener('pointerdown', e => {
            const overlay = e.target instanceof Element ? e.target.closest('.modal-overlay') : null;
            modalPointerStartedOnOverlay = Boolean(overlay && overlay.classList.contains('active') && e.target === overlay);
        }, true);

        document.addEventListener('click', e => {
            const overlay = e.target instanceof Element ? e.target.closest('.modal-overlay') : null;
            if (!overlay || !overlay.classList.contains('active')) {
                modalPointerStartedOnOverlay = false;
                return;
            }

            if (e.target === overlay && modalPointerStartedOnOverlay) {
                if (overlay.id === 'mapPreviewModal' && typeof closeMapPreview === 'function') {
                    closeMapPreview();
                } else {
                    closeModal(overlay.id);
                }
            }
            modalPointerStartedOnOverlay = false;
        });
