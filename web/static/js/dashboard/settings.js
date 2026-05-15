        function initSettingsForm() {
            const form = document.getElementById('settingsForm');
            if (!form) return;

            const submitBtn = document.getElementById('settingsSubmitBtn');
            const statusEl = document.getElementById('settingsSaveStatus');
            const defaultStatus = statusEl ? statusEl.textContent : '';
            let initialSnapshot = '';

            const setSaveStatus = (message, type = '') => {
                if (!statusEl) return;
                statusEl.textContent = message;
                statusEl.classList.remove('success', 'error');
                if (type) statusEl.classList.add(type);
            };

            const getSettingsSnapshot = () => {
                const formData = new FormData(form);
                const snapshot = {};
                formData.forEach((value, key) => {
                    snapshot[key] = value;
                });
                snapshot.run_enable_coord_drift = Boolean(form.elements.run_enable_coord_drift?.checked);
                snapshot.run_enable_duration_random = Boolean(form.elements.run_enable_duration_random?.checked);
                snapshot.run_enable_cadence_random = Boolean(form.elements.run_enable_cadence_random?.checked);
                return JSON.stringify(Object.keys(snapshot).sort().reduce((acc, key) => {
                    acc[key] = snapshot[key];
                    return acc;
                }, {}));
            };

            const updateDirtyState = () => {
                const isDirty = getSettingsSnapshot() !== initialSnapshot;
                form.classList.toggle('settings-dirty', isDirty);
                if (isDirty && !form.classList.contains('settings-saving')) {
                    setSaveStatus(defaultStatus, '');
                }
            };

            initialSnapshot = getSettingsSnapshot();
            form.addEventListener('input', updateDirtyState);
            form.addEventListener('change', updateDirtyState);

            form.addEventListener('submit', async (e) => {
                e.preventDefault();
                const formData = new FormData(e.target);
                const data = {};

                formData.forEach((value, key) => {
                    data[key] = value;
                });

                data.run_enable_coord_drift = Boolean(e.target.elements.run_enable_coord_drift?.checked);
                data.run_enable_duration_random = Boolean(e.target.elements.run_enable_duration_random?.checked);
                data.run_enable_cadence_random = Boolean(e.target.elements.run_enable_cadence_random?.checked);
                data.run_split_count = parseInt(data.run_split_count, 10) || 10;
                const driftMeters = parseFloat(data.run_coord_drift_meters);
                data.run_coord_drift_meters = Number.isFinite(driftMeters) && driftMeters >= 0 ? Math.min(driftMeters, 15) : 3;
                if (e.target.elements.run_coord_drift_meters) {
                    e.target.elements.run_coord_drift_meters.value = data.run_coord_drift_meters;
                }
                const submittedSnapshot = getSettingsSnapshot();
                let savedSuccessfully = false;

                if (submitBtn) {
                    submitBtn.disabled = true;
                    submitBtn.textContent = '保存中...';
                }
                form.classList.add('settings-saving');
                setSaveStatus('正在保存设置...', '');

                try {
                    const response = await fetch('/api/settings', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(data)
                    });

                    const contentType = response.headers.get('content-type') || '';
                    const responseCopy = response.clone();
                    let result = null;
                    let rawText = '';
                    if (contentType.includes('application/json')) {
                        try {
                            result = await response.json();
                        } catch (err) {
                            rawText = await responseCopy.text();
                        }
                    } else {
                        rawText = await response.text();
                    }

                    if (!response.ok) {
                        throw new Error(result?.message || rawText || `请求异常 (Status: ${response.status})`);
                    }

                    if (result?.success) {
                        savedSuccessfully = true;
                        initialSnapshot = submittedSnapshot;
                        form.classList.remove('settings-dirty');
                        setSaveStatus(defaultStatus, '');
                        showToast('设置已成功保存，部分改动可能需要重启服务生效。', 'success');
                    } else {
                        throw new Error(result?.message || rawText || '未知错误');
                    }
                } catch (err) {
                    const message = err?.message || String(err);
                    setSaveStatus('保存失败：' + message, 'error');
                    showToast('保存失败：' + message, 'error');
                } finally {
                    form.classList.remove('settings-saving');
                    if (savedSuccessfully) {
                        updateDirtyState();
                    }
                    if (submitBtn) {
                        submitBtn.disabled = false;
                        submitBtn.textContent = '保存设置';
                    }
                }
            });
        }
