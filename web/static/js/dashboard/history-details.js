        async function loadAllRunDetails() {
            if (!window.currentHistoryData || window.currentHistoryData.length === 0) {
                showAlert("当前学期没有任何历史记录");
                return;
            }

            const btn = document.getElementById('loadDetailsBtn');
            btn.disabled = true;
            const originalText = btn.innerHTML;

            const userId = document.getElementById('current_history_user').value;
            const termVal = document.getElementById('historyTermSelect').value;
            const token = document.getElementById('current_history_token').value;

            let loadedCount = 0;
            const totalCount = window.currentHistoryData.length;

            for (let i = 0; i < totalCount; i++) {
                const currentModalUserId = document.getElementById('current_history_user').value;
                if (currentModalUserId !== userId || !document.getElementById('historyModal').classList.contains('active')) {
                    // Modal was closed or user changed, just exit silently.
                    return;
                }

                let run = window.currentHistoryData[i];

                // If it already seems correctly hydrated (not zeroes), skip to save time.
                // But Yun api might natively have zeroes if the run was truly 0 duration, 
                // we'll fetch anyway if it's currently 0 to be sure.
                let currentCadence = run.recodeCadence || run.cadence || run.runSteps || 0;
                if (run.duration > 0 && run.recodePace > 0 && currentCadence > 0) {
                    loadedCount++;
                    continue;
                }

                btn.innerHTML = `正在获取... (${loadedCount + 1}/${totalCount})`;

                try {
                    const url = `/api/users/${userId}/history_detail?term_value=${encodeURIComponent(termVal)}&run_id=${encodeURIComponent(run.id)}&token=${encodeURIComponent(token)}`;
                    const response = await fetch(url);
                    const result = await response.json();

                    if (result.success && result.data && result.data.data) {
                        const runDetail = result.data.data;
                        console.log("Run Detail for " + run.id + ":", runDetail); // Debug

                        run.duration = runDetail.duration || 0;
                        run.recodePace = runDetail.recodePace || 0;
                        run.recodeCadence = runDetail.recodeCadence || runDetail.cadence || runDetail.runSteps || 0;

                        // Robust check for qualification (handle 1, "1", true, etc.)
                        const q = runDetail.qualified;
                        const iq = runDetail.isQualified;
                        const qs = runDetail.qualifiedStatus;

                        const isOk = (q == 1 || q == "1" || q === true ||
                            iq == 1 || iq == "1" || iq === true ||
                            qs == 1 || qs == "1" || qs === "合格");

                        run.qualified = isOk ? 1 : 0;

                        let durDisplay = Math.floor(run.duration / 60) + "分" + (run.duration % 60) + "秒";
                        let paceDisplay = "-";
                        if (run.recodePace > 0) {
                            let m = Math.floor(run.recodePace);
                            let s = Math.round((run.recodePace % 1) * 60).toString().padStart(2, '0');
                            paceDisplay = m + "'" + s + '"';
                        }
                        
                        let cadenceDisplay = '<span style="color:var(--text-secondary); font-size:0.9em;">待补全</span>';
                        if (run.recodeCadence > 0) {
                            cadenceDisplay = `<span style="font-size:1em">${run.recodeCadence}</span> <span style="font-size:0.8em; color:var(--text-secondary)">步/分</span>`;
                        } else if (runDetail.runSteps > 0 && run.duration > 0) {
                            let calculatedCadence = Math.round(runDetail.runSteps / (run.duration / 60));
                            cadenceDisplay = `<span style="font-size:1em">${calculatedCadence}</span> <span style="font-size:0.8em; color:var(--text-secondary)">步/分</span>`;
                            run.recodeCadence = calculatedCadence;
                        }

                        const durTd = document.getElementById(`dur_${run.id}`);
                        const paceTd = document.getElementById(`pace_${run.id}`);
                        const cadenceTd = document.getElementById(`cadence_${run.id}`);
                        const statusSpan = document.getElementById(`status_${run.id}`);

                        if (durTd) durTd.innerHTML = durDisplay;
                        if (paceTd) paceTd.innerHTML = paceDisplay;
                        if (cadenceTd) cadenceTd.innerHTML = cadenceDisplay;
                        if (statusSpan) {
                            if (isOk) {
                                statusSpan.className = 'badge badge-success';
                                statusSpan.innerText = '合格';
                            } else {
                                statusSpan.className = 'badge badge-error';
                                statusSpan.innerText = '未合格';
                            }
                        }
                    }
                } catch (e) {
                    console.error("加载详情失败: ", e);
                }

                loadedCount++;
                // Avoid ratelimiting the Yun server (sleep 650 ms)
                await new Promise(r => setTimeout(r, 650));
            }

            btn.innerHTML = "补全信息完成";
            setTimeout(() => {
                btn.innerHTML = originalText;
                btn.disabled = false;
            }, 3000);
        }
        // --- Route Map Preview Logic ---
        function safeJS(str) {
            if (typeof str !== 'string') return str;
            return str.replace(/'/g, "\\'");
        }

