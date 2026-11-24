        async function testQQNotify(type) {
            const qqNumber = document.getElementById(`${type}_qq_number`).value;
            const notifyType = document.getElementById(`${type}_qq_notify_type`).value;

            if (!qqNumber) {
                showAlert('请填写 QQ 号/群号');
                return;
            }

            try {
                const formData = new FormData();
                formData.append('qq_number', qqNumber);
                formData.append('qq_notify_type', notifyType);

                const response = await fetch('/test_qq_notify', {
                    method: 'POST',
                    body: formData
                });
                const result = await response.json();
                showAlert(result.message);
            } catch (error) {
                showAlert('网络连通异常: ' + error);
            }
        }

        function copyCloudData() {
            if (!window.currentHistoryData || window.currentHistoryData.length === 0) {
                showToast('当前没有可复制的数据', 'error');
                return;
            }
            
            let tsv = "运动结束时间\t状态\t耗时\t配速\t步频\t里程(km)\n";
            
            window.currentHistoryData.forEach(run => {
                let rtime = run.recordEndTime || run.endTime || run.recordDate || "-";
                
                let rawDur = run.duration || 0;
                let durStr = (rawDur === 0) ? "待补全" : (Math.floor(rawDur / 60) + "分" + (rawDur % 60) + "秒");
                
                let rawPace = run.recodePace || 0;
                let paceStr = (rawPace === 0) ? "待补全" : "-";
                if (rawPace > 0) {
                    let m = Math.floor(rawPace);
                    let s = Math.round((rawPace % 1) * 60).toString().padStart(2, '0');
                    paceStr = m + "'" + s + '"';
                }
                
                let cadence = run.recodeCadence || run.cadence || run.stepRate || run.stepNum || run.stepFrequency || run.runSteps || 0;
                if (!cadence && rawDur > 0) {
                    let possibleSteps = run.StepNumber || run.recordStepNum || run.recordStep || run.steps || 0;
                    if (possibleSteps > 0) {
                        cadence = Math.round(possibleSteps / (rawDur / 60));
                    }
                }
                let cadenceStr = cadence > 0 ? cadence : "待补全";
                
                const q = run.qualified;
                const iq = run.isQualified;
                const qs = run.qualifiedStatus;
                const isOkFast = (q == 1 || q == "1" || q === true || iq == 1 || iq == "1" || iq === true || qs == 1 || qs == "1" || qs === "合格");
                let statusStr = isOkFast ? "合格" : "未合格";
                
                let mileage = run.recordMileage || '0';
                
                tsv += `${rtime}\t${statusStr}\t${durStr}\t${paceStr}\t${cadenceStr}\t${mileage}\n`;
            });
            
            navigator.clipboard.writeText(tsv).then(() => {
                showToast('数据已复制到剪贴板，可直接粘贴至 Excel', 'success');
            }).catch(err => {
                showToast('复制失败，请重试或检查浏览器权限', 'error');
            });
        }

        async function viewHistory(userId, username) {
            document.getElementById('historyModalTitle').innerText = '云端记录 - ' + username;
            
            const btn = document.getElementById('loadDetailsBtn');
            btn.innerHTML = '补全信息';
            btn.disabled = false;

            openModal('historyModal');
            document.getElementById('historyLoading').style.display = 'block';
            document.getElementById('historyError').style.display = 'none';
            document.getElementById('historyTableContainer').style.display = 'none';
            document.getElementById('historyTermSelect').style.display = 'none';
            document.getElementById('current_history_user').value = userId;

            try {
                // fetch terms
                const response = await fetch(`/api/users/${userId}/terms`);
                const result = await response.json();

                if (result.success && result.data && result.data.length > 0) {
                    const rawTerms = result.data;
                    
                    // 严格按时间倒序排序学期（最新学期排在最前）
                    const sortedRawTerms = [...rawTerms].sort((a, b) => {
                        const getKey = (t) => {
                            if (t.sjd && t.sjd.includes('-')) {
                                const start = t.sjd.split('-')[0].trim();
                                if (start.length >= 8) return start;
                            }
                            const keyStr = t.key || t.name || '';
                            const yearMatch = keyStr.match(/(\d{4})/);
                            const year = yearMatch ? parseInt(yearMatch[1], 10) : 2000;
                            const isTerm2 = keyStr.includes('二') || String(t.xq) === '2';
                            return `${year}_${isTerm2 ? 2 : 1}`;
                        };
                        return getKey(b).localeCompare(getKey(a));
                    });

                    const termData = sortedRawTerms.map(t => ({ id: t.value, name: t.key }));
                    
                    // 智能识别当前在读学期（优先根据 sjd 时间区间如 2026.09.01-2027.01.31 匹配当前日期）
                    const today = new Date();
                    const pad = (n) => String(n).padStart(2, '0');
                    const todayStr = `${today.getFullYear()}.${pad(today.getMonth() + 1)}.${pad(today.getDate())}`;
                    
                    let currentTerm = sortedRawTerms.find(t => {
                        if (t.sjd && t.sjd.includes('-')) {
                            const parts = t.sjd.split('-');
                            if (parts.length === 2) {
                                const start = parts[0].trim();
                                const end = parts[1].trim();
                                return todayStr >= start && todayStr <= end;
                            }
                        }
                        return false;
                    });
                    if (!currentTerm) {
                        currentTerm = sortedRawTerms[0];
                    }
                    window.currentActiveTermValue = currentTerm ? currentTerm.value : termData[0].id;
                    window.allTermsMap = new Map(sortedRawTerms.map(t => [t.value, t.key]));

                    const termContainer = document.getElementById('history_term_modern_container');
                    termContainer.style.display = 'block';
                    
                    let termMs = ModernSelect.instances.get('history_term_modern_container');
                    const config = {
                        data: termData,
                        originalSelect: document.getElementById('historyTermSelect'),
                        placeholder: '切换学期...',
                        enableSort: false, // 严格保持排好的时间倒序，禁止拼音字典排序
                        onSelect: () => loadTermHistory(),
                        enableSearch: false,
                        fullScreenMobile: false
                    };
                    
                    if (!termMs) {
                        termMs = new ModernSelect('history_term_modern_container', config);
                    } else {
                        termMs.enableSort = false;
                        termMs.data = termData;
                        termMs.selectedValue = window.currentActiveTermValue;
                        termMs.onSelect = config.onSelect;
                        termMs.init();
                    }
                    
                    document.getElementById('current_history_token').value = result.token;

                    // 默认选择识别出的当前在读学期 (由于配置了 onSelect，这会自动触发该学期的 loadTermHistory)
                    if (window.currentActiveTermValue) {
                        termMs.setValue(window.currentActiveTermValue);
                    }
                } else {
                    document.getElementById('historyLoading').style.display = 'none';
                    document.getElementById('historyError').style.display = 'block';
                    document.getElementById('historyError').innerText = '获取失败: ' + (result.message || '没有任何学期数据');
                }
            } catch (error) {
                document.getElementById('historyLoading').style.display = 'none';
                document.getElementById('historyError').style.display = 'block';
                document.getElementById('historyError').innerText = '网络错误: ' + error;
            }
        }

        function downloadFile(filename, content, type = 'text/csv;charset=utf-8;') {
            const blob = new Blob(type.includes('csv') ? ["\ufeff" + content] : [content], { type: type });
            const link = document.createElement("a");
            const url = URL.createObjectURL(blob);
            link.setAttribute("href", url);
            link.setAttribute("download", filename);
            link.style.visibility = 'hidden';
            document.body.appendChild(link);
            link.click();
            document.body.removeChild(link);
        }

        function exportLocalHistory() {
            if (!window.currentLocalLogs || window.currentLocalLogs.length === 0) {
                showAlert("没有日志记录可导出");
                return;
            }
            let csv = "记录时间,执行状态,结果输出\n";
            window.currentLocalLogs.forEach(log => {
                let msg = (log.message || "").replace(/"/g, '""');
                csv += `"${log.run_time}","${log.status}","${msg}"\n`;
            });
            downloadFile("本地运行日志.csv", csv);
        }

        async function exportRunDetail(runId, mileage) {
            const userId = document.getElementById('current_history_user').value;
            const termVal = document.getElementById('historyTermSelect').value;
            const token = document.getElementById('current_history_token').value;

            try {
                const url = `/api/users/${userId}/history_detail?term_value=${encodeURIComponent(termVal)}&run_id=${encodeURIComponent(runId)}&token=${encodeURIComponent(token)}`;
                const response = await fetch(url);
                const result = await response.json();

                if (result.success) {
                    const dataStr = JSON.stringify(result.data, null, 2);
                    downloadFile(`tasklist_${mileage}km_${runId}.json`, dataStr, 'application/json');
                } else {
                    showAlert("获取路线配置失败: " + result.message);
                }
            } catch (err) {
                showAlert("网络或导出异常: " + err);
            }
        }

        async function viewLocalHistory(userId, username) {
            window.currentViewingUserId = userId;
            document.getElementById('localHistoryModalTitle').innerText = `运行日志 - ${username}`;
            document.getElementById('localHistoryLoading').style.display = 'block';
            document.getElementById('localHistoryTableContainer').style.display = 'none';
            document.getElementById('localHistoryError').style.display = 'none';

            openModal('localHistoryModal');

            try {
                const response = await fetch(`/api/users/${userId}/local_logs`);
                const result = await response.json();

                if (result.success) {
                    window.currentLocalLogs = result.data;
                    document.getElementById('exportLocalHistoryBtn').style.display = 'block';
                    document.getElementById('clearLocalHistoryBtn').style.display = 'block';

                    const tbody = document.getElementById('localHistoryTableBody');
                    if (!result.data || result.data.length === 0) {
                        tbody.innerHTML = '<tr><td colspan="3"><div class="empty-state">尚无打卡日志记录</div></td></tr>';
                    } else {
                        let html = '';
                        result.data.forEach(log => {
                            let badgeHtml = '';
                            if (log.status === 'Success' || log.status === '已完成') badgeHtml = '<span class="badge badge-success badge-status">已完成</span>';
                            else if (log.status === 'Running' || log.status === '运行中') badgeHtml = '<span class="badge badge-info badge-status">运行中</span>';
                            else if (log.status === 'Pending' || log.status === '未运行') badgeHtml = '<span class="badge badge-neutral badge-status">未运行</span>';
                            else if (log.status === 'Failed' || log.status === '失败') badgeHtml = '<span class="badge badge-error badge-status">失败</span>';
                            else if (log.status === '已达标' || (log.status && log.status.includes('Target Reached'))) badgeHtml = '<span class="badge badge-warning badge-status">已达标</span>';
                            else badgeHtml = `<span class="badge badge-neutral badge-status">${escapeHtml(log.status)}</span>`;

                            html += `<tr>
                                <td data-label="记录时间" style="color:var(--text-muted); font-size:13px;">${log.run_time}</td>
                                <td data-label="执行状态">${badgeHtml}</td>
                                <td data-label="结果输出">
                                    <div style="background:rgba(0,0,0,0.2); padding:8px; border-radius:6px; font-family:monospace; font-size:12px; white-space:pre-wrap; word-break:break-all; color:var(--text-secondary);">${log.message}</div>
                                </td>
                            </tr>`;
                        });
                        tbody.innerHTML = html;
                    }
                    document.getElementById('localHistoryLoading').style.display = 'none';
                    document.getElementById('localHistoryTableContainer').style.display = 'block';
                } else {
                    document.getElementById('localHistoryLoading').style.display = 'none';
                    document.getElementById('localHistoryError').style.display = 'block';
                    document.getElementById('localHistoryError').innerText = '数据获取失败: ' + (result.message || '未知错误');
                }
            } catch (error) {
                document.getElementById('localHistoryLoading').style.display = 'none';
                document.getElementById('localHistoryError').style.display = 'block';
                document.getElementById('localHistoryError').innerText = '网络异常: ' + error;
            }
        }

        async function loadTermHistory() {
            document.getElementById('historyLoading').style.display = 'block';
            document.getElementById('historyTableContainer').style.display = 'none';
            document.getElementById('historyError').style.display = 'none';

            try {
                const userId = document.getElementById('current_history_user').value;
                const termVal = document.getElementById('historyTermSelect').value;
                const token = document.getElementById('current_history_token').value;
                const isCurrent = (termVal === window.currentActiveTermValue) ? 1 : 0;
                const termName = (window.allTermsMap && window.allTermsMap.get(termVal)) || '';

                const url = `/api/users/${userId}/history_by_term?term_value=${encodeURIComponent(termVal)}&token=${encodeURIComponent(token)}&is_current=${isCurrent}&term_name=${encodeURIComponent(termName)}`;
                const response = await fetch(url);
                const result = await response.json();

                if (result.success) {
                    window.currentHistoryData = result.data;
                    const tbody = document.getElementById('historyTableBody');
                    let termHtml = '<div>';

                    let totalRuns = result.data ? result.data.length : 0;
                    let qualifiedRuns = 0;
                    let morningRuns = 0;
                    let nightRuns = 0;
                    if (result.summary) {
                        totalRuns = result.summary.total_runs != null ? result.summary.total_runs : totalRuns;
                        qualifiedRuns = result.summary.raw_qualified_runs != null ? result.summary.raw_qualified_runs : qualifiedRuns;
                        morningRuns = result.summary.morning_qualified || 0;
                        nightRuns = result.summary.night_qualified || 0;
                    } else if (result.data) {
                        result.data.forEach(run => {
                            const q = run.qualified;
                            const iq = run.isQualified;
                            const qs = run.qualifiedStatus;
                            const ok = (q == 1 || q == "1" || q === true ||
                                iq == 1 || iq == "1" || iq === true ||
                                qs == 1 || qs == "1" || qs === "合格");
                            if (ok) {
                                qualifiedRuns++;
                                if (run.run_period === 'morning') morningRuns++;
                                else if (run.run_period === 'night') nightRuns++;
                            }
                        });
                    }

                    document.getElementById('termStats').style.display = 'flex';
                    document.getElementById('termTotalRuns').innerText = totalRuns;
                    document.getElementById('termQualifiedCount').innerText = qualifiedRuns;
                    const morningEl = document.getElementById('termMorningCount');
                    const nightEl = document.getElementById('termNightCount');
                    if (morningEl) morningEl.innerText = morningRuns;
                    if (nightEl) nightEl.innerText = nightRuns;

                    if (!result.data || result.data.length === 0) {
                        termHtml += `<div class="empty-state" style="padding:20px;">该学期尚无相关打卡记录</div>`;
                    } else {
                        termHtml += '<div class="table-responsive" style="margin-bottom:0;"><table id="historyTable"><thead><tr><th>运动结束时间</th><th>状态</th><th>耗时</th><th>配速</th><th>步频</th><th>里程</th></tr></thead><tbody>';
                        result.data.forEach(run => {
                            let rtime = run.recordEndTime || run.endTime || run.recordDate || "-";
                            let displayTime = rtime;
                            if (rtime.includes(" ")) {
                                let parts = rtime.split(" ");
                                displayTime = `<div>${parts[0]}</div><div style="color:var(--text-secondary); font-size:0.9em; margin-top:2px;">${parts[1]}</div>`;
                            }
                            let periodBadge = '';
                            if (run.run_period === 'morning') {
                                periodBadge = '<div style="margin-top:3px;"><span style="display:inline-block; font-size:10px; padding:1px 5px; border-radius:4px; background:rgba(251,191,36,0.16); color:#fbbf24; border:1px solid rgba(251,191,36,0.3);">☀️ 晨跑</span></div>';
                            } else if (run.run_period === 'night') {
                                periodBadge = '<div style="margin-top:3px;"><span style="display:inline-block; font-size:10px; padding:1px 5px; border-radius:4px; background:rgba(129,140,248,0.16); color:#818cf8; border:1px solid rgba(129,140,248,0.3);">🌙 夜跑</span></div>';
                            }
                            displayTime += periodBadge;

                            let rawDur = run.duration || 0;
                            let durDisplay = (rawDur === 0) ? '<span style="color:var(--text-secondary); font-size:0.9em;">待补全</span>' : (Math.floor(rawDur / 60) + "分" + (rawDur % 60) + "秒");

                            let rawPace = run.recodePace || 0;
                            let paceDisplay = (rawPace === 0) ? '<span style="color:var(--text-secondary); font-size:0.9em;">待补全</span>' : "-";
                            if (rawPace > 0) {
                                let m = Math.floor(rawPace);
                                let s = Math.round((rawPace % 1) * 60).toString().padStart(2, '0');
                                paceDisplay = m + "'" + s + '"';
                            }
                            
                            let cadence = run.recodeCadence || run.cadence || run.stepRate || run.stepNum || run.stepFrequency || run.runSteps || 0;
                            // 尝试通过可能的步数字段和耗时计算步频
                            if (!cadence && rawDur > 0) {
                                let possibleSteps = run.StepNumber || run.recordStepNum || run.recordStep || run.steps || 0;
                                if (possibleSteps > 0) {
                                    cadence = Math.round(possibleSteps / (rawDur / 60));
                                }
                            }
                            let cadenceDisplay = cadence > 0 ? `<span style="font-size:1em">${cadence}</span> <span style="font-size:0.8em; color:var(--text-secondary)">步/分</span>` : '<span style="color:var(--text-secondary); font-size:0.9em;">待补全</span>';

                            // If the list API already provides it (sometimes it does as 'qualified')
                            const q = run.qualified;
                            const iq = run.isQualified;
                            const isOkFast = (q == 1 || q == "1" || q === true || iq == 1 || iq == "1" || iq === true);
                            
                            let statusDisplay = '<span class="badge badge-error" id="status_' + run.id + '">未合格</span>';
                            if (isOkFast) {
                                statusDisplay = '<span class="badge badge-success" id="status_' + run.id + '">合格</span>';
                            }

                            termHtml += `<tr style="cursor: pointer;" onclick="previewCloudRoute('${run.id}', '${run.recordMileage || 0}')">
                                <td data-label="结束时间" style="color:var(--text-main);">${displayTime}</td>
                                <td data-label="状态">${statusDisplay}</td>
                                <td data-label="耗时" id="dur_${run.id}">${durDisplay}</td>
                                <td data-label="配速" id="pace_${run.id}">${paceDisplay}</td>
                                <td data-label="步频" id="cadence_${run.id}">${cadenceDisplay}</td>
                                <td data-label="里程" style="color:var(--success); font-weight:500;">${run.recordMileage || '0'} km</td>
                            </tr>`;
                        });
                        termHtml += '</tbody></table></div>';
                    }
                    termHtml += '</div>';
                    tbody.innerHTML = termHtml;

                    document.getElementById('historyLoading').style.display = 'none';
                    document.getElementById('historyTableContainer').style.display = 'block';
                    document.getElementById('historyButtonsWrapper').style.display = 'flex';
                    if (isCurrent === 1 && typeof loadSchedules === 'function') {
                        loadSchedules();
                    }
                } else {
                    document.getElementById('historyLoading').style.display = 'none';
                    document.getElementById('historyError').style.display = 'block';
                    document.getElementById('historyError').innerText = '学期记录提取失败: ' + (result.message || '未知错误');
                }
            } catch (error) {
                document.getElementById('historyLoading').style.display = 'none';
                document.getElementById('historyError').style.display = 'block';
                document.getElementById('historyError').innerText = '网络异常: ' + error;
            }
        }



        async function validateCredentials(type) {
            const username = document.getElementById(`${type}_yun_username`).value;
            const password = document.getElementById(`${type}_yun_credential`).value;
            const school_id = document.getElementById(`${type}_school_id`).value;
            const msgDiv = document.getElementById(`${type}_validation_msg`);
            const btn = document.getElementById(`${type}_validate_btn`);

            if (!username || (type === 'add' && !password)) {
                msgDiv.innerHTML = '<span style="color:var(--danger)">请先填写学号和密码</span>';
                return;
            }

            btn.disabled = true;
            btn.innerHTML = '正在验证...';
            msgDiv.innerHTML = '<span style="color:var(--warning)">正在连接云运动服务器...</span>';

            try {
                const formData = new FormData();
                formData.append('yun_username', username);
                formData.append('yun_password', password);
                formData.append('school_id', school_id);

                const response = await fetch('/users/validate', {
                    method: 'POST',
                    body: formData
                });
                const result = await response.json();

                if (result.success) {
                    msgDiv.innerHTML = `<span style="color:var(--success)">${result.message}</span>`;
                } else {
                    msgDiv.innerHTML = `<span style="color:var(--danger)">${result.message}</span>`;
                }
            } catch (error) {
                msgDiv.innerHTML = `<span style="color:var(--danger)">请求失败: ${error}</span>`;
            } finally {
                btn.disabled = false;
                btn.innerHTML = '验证登录';
            }
        }

