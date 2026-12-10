(function () {

    const matchPlayers = window.matchCenterPlayers || {};


    // ------------------------------------------------------------
    // Player helpers
    // ------------------------------------------------------------

    function playerData(pid) {
        return matchPlayers[String(pid)] || matchPlayers[pid] || {};
    }


    function playerAlias(pid) {
        const player = playerData(pid);

        if (player.aliases && player.aliases.length) {
            return player.aliases[0];
        }

        return `Player ${pid}`;
    }


    function selectedIds(team) {
        return Array.from(
            document.querySelectorAll(
                `#list-${team} input[name="team_${team}"]`
            )
        ).map(input => String(input.value));
    }


    function getExternalCount(team) {
        const input = document.getElementById(`external-${team}`);
        return input ? (parseInt(input.value, 10) || 0) : 0;
    }


    function setExternalCount(team, count) {
        const input = document.getElementById(`external-${team}`);
        if (input) {
            input.value = Math.max(0, count);
        }
    }


    function updateCount(team) {
        const element = document.getElementById(`count-${team}`);

        if (element) {
            const total = selectedIds(team).length + getExternalCount(team);
            element.textContent = `(${total})`;
        }
    }


    function wireRemoveExternal(button) {
        button.addEventListener('click', () => {
            const row = button.closest('.selected-player');
            const teamBox = button.closest('.team-box');
            const team = row?.dataset.team || (teamBox?.querySelector('.player-search')?.id?.replace('search-', '') || 'a');
            row?.remove();
            setExternalCount(team, getExternalCount(team) - 1);
            updateCount(team);
        });
    }


    function addExternalPlayer(team) {
        const list = document.getElementById(`list-${team}`);
        if (!list) return;

        setExternalCount(team, getExternalCount(team) + 1);

        const row = document.createElement('div');
        row.className = 'selected-player external-player-item';
        row.dataset.team = team;

        const name = document.createElement('span');
        name.className = 'selected-player-name';
        name.style.fontStyle = 'italic';
        name.style.color = 'var(--text-muted)';
        name.textContent = `👤 ${window.matchCenterTranslations?.externalPlayer || 'Externer Spieler (+1)'}`;

        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'remove-player remove-external';
        remove.textContent = '×';

        wireRemoveExternal(remove);

        row.append(name, remove);
        list.appendChild(row);

        updateCount(team);
    }


    // ------------------------------------------------------------
    // Add player to team
    // ------------------------------------------------------------

    function addTeamPlayer(team, pid) {

        pid = String(pid);

        if (selectedIds(team).includes(pid)) {
            return;
        }

        const list = document.getElementById(`list-${team}`);

        if (!list) {
            return;
        }

        const row = document.createElement('div');
        row.className = 'selected-player';


        const name = document.createElement('span');
        name.className = 'selected-player-name';
        name.textContent = playerAlias(pid);


        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'remove-player';
        remove.textContent = '×';

        remove.addEventListener('click', () => {
            row.remove();
            updateCount(team);
        });


        const hidden = document.createElement('input');
        hidden.type = 'hidden';
        hidden.name = `team_${team}`;
        hidden.value = pid;


        row.append(name, remove, hidden);
        list.appendChild(row);

        updateCount(team);
    }


    // ------------------------------------------------------------
    // Player search
    // ------------------------------------------------------------

    function renderSearch(team) {

        const input = document.getElementById(`search-${team}`);
        const results = document.getElementById(`results-${team}`);

        if (!input || !results) {
            return;
        }


        const query = input.value.trim().toLowerCase();

        results.innerHTML = '';


        if (!query) {
            return;
        }


        const selected = new Set(selectedIds(team));


        Object.keys(matchPlayers)
            .filter(pid => !selected.has(String(pid)))
            .map(pid => ({
                pid,
                player: playerData(pid)
            }))
            .filter(({ player }) => {

                const aliases = (player.aliases || [])
                    .join(' ')
                    .toLowerCase();

                return aliases.includes(query);
            })
            .slice(0, 20)
            .forEach(({ pid }) => {

                const item = document.createElement('div');

                item.className = 'search-result';

                // Search suggestions show only the main alias.
                item.textContent = playerAlias(pid);


                item.addEventListener('click', () => {

                    addTeamPlayer(team, pid);

                    input.value = '';
                    results.innerHTML = '';

                });


                results.appendChild(item);
            });
    }


    function initTeamEditor() {
        ['a', 'b'].forEach(team => {

        const input = document.getElementById(`search-${team}`);

        input?.addEventListener(
            'input',
            () => renderSearch(team)
        );

        input?.addEventListener(
            'focus',
            () => {
                if (input.value.trim()) {
                    renderSearch(team);
                }
            }
        );

        });


    // ------------------------------------------------------------
    // Remove initially rendered players
    // ------------------------------------------------------------

        document.querySelectorAll('.remove-player:not(.remove-external)').forEach(button => {
            button.addEventListener('click', () => {
                const row = button.closest('.selected-player');
                const teamBox = button.closest('.team-box');
                const team = teamBox
                    ?.querySelector('.player-search')
                    ?.id
                    ?.replace('search-', '') || 'a';

                row?.remove();
                updateCount(team);
            });
        });

        document.querySelectorAll('.remove-external').forEach(button => {
            wireRemoveExternal(button);
        });
    }


    // ------------------------------------------------------------
    // Paste image into parser
    // ------------------------------------------------------------

    function initParserImagePaste() {
        const imageInput = document.getElementById('match-image');
        const pasteStatus = document.getElementById('paste-status');

        if (!imageInput) {
            return;
        }

        document.addEventListener('paste', event => {

            for (const item of event.clipboardData?.items || []) {

                if (!item.type.startsWith('image/')) {
                    continue;
                }


                const blob = item.getAsFile();

                if (!blob) {
                    continue;
                }


                const extension =
                    blob.type.split('/')[1] || 'png';

                const file = new File(
                    [blob],
                    `pasted-screenshot.${extension}`,
                    { type: blob.type }
                );


                const transfer = new DataTransfer();

                transfer.items.add(file);

                imageInput.files = transfer.files;


                if (pasteStatus) {
                    pasteStatus.textContent =
                        'Screenshot pasted and ready to parse.';
                }


                event.preventDefault();

                break;
            }

        });


        imageInput.addEventListener('change', () => {

            if (pasteStatus && imageInput.files.length) {

                pasteStatus.textContent =
                    `Selected: ${imageInput.files[0].name}`;
            }

        });

    }


    // ------------------------------------------------------------
    // Conflict modal
    // ------------------------------------------------------------

    function initConflictModal() {
        let conflictIndex = null;
        const conflictModal = document.getElementById('conflict-modal');

        if (!conflictModal) {
            return;
        }


    function openConflict(index, name) {

        conflictIndex = index;

        document.getElementById('conflict-name').textContent =
            name;

        document.getElementById('conflict-input').value =
            document.getElementById(`detail-${index}`).value || '';

        conflictModal.style.display = 'flex';

        document.getElementById('conflict-input').focus();
    }


    function closeConflict() {

        conflictModal.style.display = 'none';

        conflictIndex = null;
    }


    document
        .querySelectorAll('.conflict-btn')
        .forEach(button => {

            button.addEventListener(
                'click',
                () => openConflict(
                    button.dataset.index,
                    button.dataset.name
                )
            );

        });


    document
        .getElementById('conflict-save')
        ?.addEventListener('click', () => {

            if (conflictIndex === null) {
                return;
            }

            document.getElementById(
                `detail-${conflictIndex}`
            ).value =
                document.getElementById(
                    'conflict-input'
                ).value.trim();

            closeConflict();
        });


    document
        .getElementById('conflict-cancel')
        ?.addEventListener(
            'click',
            closeConflict
        );
    }


    // ------------------------------------------------------------
    // Add-player modal
    // ------------------------------------------------------------
    function initAddPlayerModal() {
        const mcForm = document.getElementById('mc-form');
        const addModal = document.getElementById('add-modal');
        const errorEl = document.getElementById('add-modal-error');
        const titleEl = document.getElementById('add-modal-title');
        const detectedRow = document.getElementById('add-detected-row');
        const choiceDiv = document.getElementById('choice');
        const teamChoiceDiv = document.getElementById('team-add-choice');
        const choiceCreateBtn = document.getElementById('choice-create-player-btn');
        const choiceExternalBtn = document.getElementById('choice-external-player-btn');
        const aliasForm = document.getElementById('alias-form');
        const aliasTextInput = document.getElementById('alias-text');
        const newForm = document.getElementById('new-form');
        const newAliasInput = document.getElementById('new-alias');
        const newSubmitBtn = document.getElementById('new-submit');

        let addPlayerName = '';
        let addTargetTeam = null;
        let addBatchContext = null;

        if (!addModal) {
            return;
        }

        function clearErrors() {
            if (errorEl) {
                errorEl.style.display = 'none';
                errorEl.textContent = '';
            }
        }

        function showModalError(msg) {
            if (errorEl) {
                errorEl.textContent = msg;
                errorEl.style.display = 'block';
            } else {
                alert(msg);
            }
        }

        // Called from parser (unmatched player name)
        function openAdd(name) {
            addTargetTeam = null;
            addBatchContext = null;
            addPlayerName = name;
            clearErrors();
            if (titleEl) titleEl.textContent = window.matchCenterTranslations?.addPlayer || 'Add player';
            if (detectedRow) {
                detectedRow.style.display = 'block';
                const nameEl = document.getElementById('add-name');
                if (nameEl) nameEl.textContent = name;
            }
            if (teamChoiceDiv) teamChoiceDiv.style.display = 'none';
            if (choiceDiv) choiceDiv.style.display = 'block';
            if (aliasForm) aliasForm.style.display = 'none';
            if (newForm) newForm.style.display = 'none';
            addModal.style.display = 'flex';
        }

        // Called from "+ Add new player" button on Team A / Team B or from Batch Modal
        window.openPlayerModal = function (team, batchContext = null) {
            addTargetTeam = team;
            addBatchContext = batchContext;
            addPlayerName = '';
            clearErrors();

            const teamLabel = team === 'a' ? 'Team A' : team === 'b' ? 'Team B' : '';
            if (titleEl) {
                titleEl.textContent = teamLabel ? `${window.matchCenterTranslations?.addPlayer || 'Add player'} (${teamLabel})` : (window.matchCenterTranslations?.addPlayer || 'Add player');
            }
            if (detectedRow) {
                detectedRow.style.display = 'none';
            }
            if (choiceDiv) choiceDiv.style.display = 'none';
            if (aliasForm) aliasForm.style.display = 'none';
            if (newForm) newForm.style.display = 'none';
            if (teamChoiceDiv) teamChoiceDiv.style.display = 'block';

            addModal.style.display = 'flex';
        };

        choiceCreateBtn?.addEventListener('click', () => {
            if (teamChoiceDiv) teamChoiceDiv.style.display = 'none';
            if (newForm) newForm.style.display = 'block';

            let query = '';
            if (addBatchContext && addBatchContext.currentSearchQuery) {
                query = addBatchContext.currentSearchQuery;
            } else if (addTargetTeam) {
                const searchInput = document.getElementById(`search-${addTargetTeam}`);
                query = searchInput ? searchInput.value.trim() : '';
            }
            if (newAliasInput) {
                newAliasInput.value = query;
            }
            setTimeout(() => {
                newAliasInput?.focus();
            }, 50);
        });

        choiceExternalBtn?.addEventListener('click', () => {
            if (addBatchContext) {
                const m = addBatchContext.match;
                const t = addBatchContext.team;
                if (m && t) {
                    m['external_' + t] = (m['external_' + t] || 0) + 1;
                }
                if (typeof addBatchContext.onComplete === 'function') {
                    addBatchContext.onComplete();
                }
                addBatchContext = null;
            } else if (addTargetTeam) {
                addExternalPlayer(addTargetTeam);
            }
            addModal.style.display = 'none';
            clearErrors();
        });

        document.querySelectorAll('.add-btn').forEach(button => {
            button.addEventListener('click', () => openAdd(button.dataset.name));
        });

        document.querySelectorAll('.ignore-btn').forEach(button => {
            button.addEventListener('click', () => {
                if (!mcForm) return;
                sessionStorage.setItem("rb48ScrollPosition", String(window.scrollY));
                sessionStorage.setItem("rb48ScrollPath", window.location.pathname);
                sessionStorage.removeItem("rb48ScrollTarget");
                mcForm.append(
                    hidden('action', 'ignore_parser_player'),
                    hidden('target_alias', button.dataset.name)
                );
                mcForm.submit();
            });
        });

        document.getElementById('add-cancel')?.addEventListener('click', () => {
            addModal.style.display = 'none';
            addBatchContext = null;
            clearErrors();
        });

        addModal.addEventListener('click', (e) => {
            if (e.target === addModal) {
                addModal.style.display = 'none';
                addBatchContext = null;
                clearErrors();
            }
        });

        document.getElementById('alias-choice')?.addEventListener('click', () => {
            if (choiceDiv) choiceDiv.style.display = 'none';
            if (aliasForm) aliasForm.style.display = 'block';
            if (aliasTextInput) {
                aliasTextInput.value = addPlayerName;
                setTimeout(() => aliasTextInput.focus(), 50);
            }
        });

        document.getElementById('new-choice')?.addEventListener('click', () => {
            if (choiceDiv) choiceDiv.style.display = 'none';
            if (newForm) newForm.style.display = 'block';
            if (newAliasInput) {
                newAliasInput.value = addPlayerName;
                setTimeout(() => newAliasInput.focus(), 50);
            }
        });

        // ------------------------------------------------------------
        // Form helpers
        // ------------------------------------------------------------
        function hidden(name, value) {
            const input = document.createElement('input');
            input.type = 'hidden';
            input.name = name;
            input.value = value;
            return input;
        }

        document.getElementById('alias-submit')?.addEventListener('click', () => {
            if (!mcForm) return;
            const chosenAlias = aliasTextInput ? aliasTextInput.value.trim() : '';
            if (!chosenAlias) {
                showModalError(window.matchCenterTranslations?.aliasEmptyError || 'Please enter an alias / name.');
                aliasTextInput?.focus();
                return;
            }
            sessionStorage.setItem("rb48ScrollPosition", String(window.scrollY));
            sessionStorage.setItem("rb48ScrollPath", window.location.pathname);
            sessionStorage.removeItem("rb48ScrollTarget");
            mcForm.append(
                hidden('action', 'add_parser_alias'),
                hidden('new_alias', chosenAlias),
                hidden('original_alias', addPlayerName),
                hidden('target_player_id', document.getElementById('alias-id').value)
            );
            mcForm.submit();
        });

        const mainPosSelect = document.getElementById('new-main-position');
        if (mainPosSelect) {
            mainPosSelect.addEventListener('change', () => {
                const val = mainPosSelect.value;
                if (val) {
                    const chk = document.querySelector(`input[name="new_positions"][value="${val}"]`);
                    if (chk) chk.checked = true;
                }
            });
        }

        newSubmitBtn?.addEventListener('click', async () => {
            const alias = newAliasInput ? newAliasInput.value.trim() : '';
            if (!alias) {
                showModalError('Please enter a player name / alias.');
                newAliasInput?.focus();
                return;
            }

            const mainPos = mainPosSelect ? mainPosSelect.value : '';
            const calibration = document.querySelector('input[name="new_calibration"]:checked')?.value || 'average';
            const certainty = document.querySelector('input[name="new_certainty"]:checked')?.value || 'uncertain';
            const positions = Array.from(document.querySelectorAll('input[name="new_positions"]:checked')).map(i => i.value);

            // If opened from "+ Add new player" under Team A / Team B, create and add dynamically!
            if (addTargetTeam) {
                newSubmitBtn.disabled = true;
                clearErrors();

                const formData = new FormData();
                formData.set('action', 'create_player');
                formData.set('new_alias', alias);
                formData.set('calibration', calibration);
                formData.set('certainty', certainty);
                formData.set('target_team', addTargetTeam);
                if (mainPos) formData.set('main_position', mainPos);
                positions.forEach(pos => formData.append('new_positions', pos));

                try {
                    const response = await fetch('/match-center', {
                        method: 'POST',
                        headers: {
                            'X-Requested-With': 'XMLHttpRequest'
                        },
                        body: formData
                    });

                    const data = await response.json();
                    if (response.ok && data.success) {
                        const pid = String(data.player_id);
                        matchPlayers[pid] = {
                            aliases: [data.alias],
                            main_position: data.main_position || mainPos || null
                        };

                        if (addBatchContext) {
                            const m = addBatchContext.match;
                            const t = addBatchContext.team;
                            if (m && t) {
                                const pidNum = parseInt(pid, 10) || pid;
                                if (!m['team_' + t].map(String).includes(String(pidNum))) {
                                    m['team_' + t].push(pidNum);
                                }
                            }
                            if (typeof addBatchContext.onComplete === 'function') {
                                addBatchContext.onComplete();
                            }
                            addBatchContext = null;
                        } else {
                            addTeamPlayer(addTargetTeam, pid);

                            // Clear search input if it had the alias
                            const searchInput = document.getElementById(`search-${addTargetTeam}`);
                            if (searchInput) searchInput.value = '';
                        }

                        addModal.style.display = 'none';
                        clearErrors();
                    } else {
                        showModalError(data.error || 'Failed to create player.');
                    }
                } catch (err) {
                    console.error('Error creating player:', err);
                    showModalError('Error connecting to server. Please try again.');
                } finally {
                    newSubmitBtn.disabled = false;
                }
            } else if (mcForm) {
                // Parser flow
                sessionStorage.setItem("rb48ScrollPosition", String(window.scrollY));
                sessionStorage.setItem("rb48ScrollPath", window.location.pathname);
                sessionStorage.removeItem("rb48ScrollTarget");
                mcForm.append(
                    hidden('action', 'create_parser_player'),
                    hidden('new_alias', alias),
                    hidden('calibration', calibration),
                    hidden('certainty', certainty)
                );
                if (mainPos) {
                    mcForm.append(hidden('main_position', mainPos));
                }
                positions.forEach(pos => {
                    mcForm.append(hidden('new_positions', pos));
                });
                mcForm.submit();
            }
        });
    }


    // ------------------------------------------------------------
    // Suggested Teams & Transfer into Enter a Match
    // ------------------------------------------------------------
    function initGeneratedTeamTransfer() {
        const generated = document.getElementById('generated-teams');
        const transferBtn = document.getElementById('transfer-teams-btn');

        if (!generated || !transferBtn) {
            return;
        }

        transferBtn.addEventListener('click', () => {
            try {
                const teams = JSON.parse(generated.textContent);

                document
                    .querySelectorAll('#match-form .team-box')
                    .forEach((box, index) => {
                        const teamKey = index === 0 ? 'a' : 'b';
                        const team = teams[teamKey];
                        const list = box.querySelector('.player-list');

                        if (!list || !team) {
                            return;
                        }

                        list.innerHTML = '';
                        setExternalCount(teamKey, 0);
                        team.forEach(pid => {
                            addTeamPlayer(teamKey, pid);
                        });
                        updateCount(teamKey);
                    });

                document
                    .getElementById('enter-match')
                    ?.scrollIntoView({
                        behavior: 'smooth',
                        block: 'start'
                    });

            } catch (error) {
                console.error('Could not transfer generated teams:', error);
            }
        });
    }


    // ------------------------------------------------------------
    // Save Match & Update Glicko (Modal without page jumping)
    // ------------------------------------------------------------
    // Match Save & Evening Batch Modal
    // ------------------------------------------------------------
    function initMatchSaveForm() {
        const matchForm = document.getElementById('match-form');
        const saveModal = document.getElementById('match-saved-modal');
        const saveMsg = document.getElementById('saved-modal-message');
        const saveDoneBtn = document.getElementById('saved-modal-done');

        const batchModal = document.getElementById('batch-save-modal');
        const batchContainer = document.getElementById('batch-matches-container');
        const batchAddBtn = document.getElementById('batch-add-match-btn');
        const batchCancelBtn = document.getElementById('batch-cancel-btn');
        const batchConfirmBtn = document.getElementById('batch-confirm-btn');
        const batchDateBadge = document.getElementById('batch-modal-date-badge');
        const batchError = document.getElementById('batch-modal-error');

        if (!matchForm || !saveModal) {
            return;
        }

        saveDoneBtn?.addEventListener('click', () => {
            saveModal.style.display = 'none';
        });

        saveModal.addEventListener('click', (e) => {
            if (e.target === saveModal) {
                saveModal.style.display = 'none';
            }
        });

        let currentBatchMatches = [];
        let currentBatchDate = '';

        function renderBatchModal() {
            if (!batchContainer) return;
            batchContainer.innerHTML = '';
            if (batchError) {
                batchError.style.display = 'none';
                batchError.textContent = '';
            }

            const trans = window.matchCenterTranslations || {};
            const customizeText = trans.customizeTeams || 'Anpassen';
            const doneText = trans.doneEditing || 'Fertig';
            const removeText = trans.removeGame || 'Entfernen';
            const gameTpl = trans.gameLabel || 'Spiel {number}';

            currentBatchMatches.forEach((m, idx) => {
                const card = document.createElement('div');
                card.className = 'batch-match-card';

                // Header
                const header = document.createElement('div');
                header.className = 'batch-match-header';

                const title = document.createElement('div');
                title.className = 'batch-match-title';
                const gameNum = gameTpl.replace('{number}', idx + 1);
                const pitchLabel = m.pitch === 'hf' ? 'Halbfeld (HF)' : 'Soccerbox (BOX)';
                const lblA = m.label_a || 'Team A';
                const lblB = m.label_b || 'Team B';
                const matchupBadge = (m.is_tournament || lblA !== 'Team A' || lblB !== 'Team B')
                    ? ` <span style="font-size: 12px; color: #80deea; font-weight: 700;">· ${lblA} vs ${lblB}</span>`
                    : '';
                const tournBadge = m.is_tournament
                    ? ` <span style="font-size: 11px; background: rgba(255, 213, 79, 0.16); color: #ffd54f; border: 1px solid rgba(255, 213, 79, 0.35); padding: 1px 6px; border-radius: 4px; font-weight: 600;">🏆 Turnier (0,5×)</span>`
                    : '';
                title.innerHTML = `<span>⚽ ${gameNum}</span>${matchupBadge} <span class="muted" style="font-size: 12px; font-weight: normal; background: rgba(255, 255, 255, 0.05); padding: 2px 6px; border-radius: 4px;">${pitchLabel}</span>${tournBadge}`;

                const actions = document.createElement('div');
                actions.className = 'batch-match-actions';

                // Customize / Anpassen button
                const editBtn = document.createElement('button');
                editBtn.type = 'button';
                editBtn.className = 'batch-btn-sm' + (m.isEditing ? ' batch-btn-active' : '');
                editBtn.innerHTML = m.isEditing ? `✓ ${doneText}` : `✏️ ${customizeText}`;
                editBtn.title = m.isEditing ? 'Bearbeitung abschließen' : 'Teams anpassen';
                editBtn.addEventListener('click', () => {
                    m.isEditing = !m.isEditing;
                    renderBatchModal();
                });
                actions.appendChild(editBtn);

                // Remove button (only if more than 1 match)
                if (currentBatchMatches.length > 1) {
                    const removeBtn = document.createElement('button');
                    removeBtn.type = 'button';
                    removeBtn.className = 'batch-btn-sm batch-btn-remove';
                    removeBtn.innerHTML = `✕ ${removeText}`;
                    removeBtn.title = 'Dieses Spiel entfernen';
                    removeBtn.addEventListener('click', () => {
                        currentBatchMatches.splice(idx, 1);
                        renderBatchModal();
                    });
                    actions.appendChild(removeBtn);
                }

                header.appendChild(title);
                header.appendChild(actions);
                card.appendChild(header);

                // Body
                const body = document.createElement('div');
                body.className = 'batch-match-body';

                function renderTeamBox(teamKey) {
                    const box = document.createElement('div');
                    box.className = `batch-team-box team-${teamKey}`;

                    const teamName = document.createElement('div');
                    teamName.className = 'batch-team-name';
                    const count = (m['team_' + teamKey] ? m['team_' + teamKey].length : 0) + (m['external_' + teamKey] || 0);
                    const displayLabel = teamKey === 'a' ? (m.label_a || 'Team A') : (m.label_b || 'Team B');
                    teamName.textContent = `${displayLabel} (${count})`;
                    if (displayLabel === 'Team C') {
                        teamName.style.color = '#ffd54f';
                        box.style.borderLeftColor = '#ffd54f';
                    } else if (displayLabel === 'Team D') {
                        teamName.style.color = '#ce93d8';
                        box.style.borderLeftColor = '#ce93d8';
                    } else if (displayLabel === 'Team B' && teamKey === 'a') {
                        teamName.style.color = '#ff8a9e';
                        box.style.borderLeftColor = '#ff6b81';
                    }

                    const chips = document.createElement('div');
                    chips.className = 'batch-players-chips';

                    (m['team_' + teamKey] || []).forEach(pid => {
                        const chip = document.createElement('span');
                        chip.className = 'batch-chip' + (m.isEditing ? ' batch-chip-removable' : '');
                        chip.textContent = playerAlias(pid);

                        if (m.isEditing) {
                            const removeBtn = document.createElement('button');
                            removeBtn.type = 'button';
                            removeBtn.className = 'batch-chip-remove';
                            removeBtn.textContent = '×';
                            removeBtn.title = 'Entfernen';
                            removeBtn.addEventListener('click', (e) => {
                                e.stopPropagation();
                                m['team_' + teamKey] = m['team_' + teamKey].filter(id => String(id) !== String(pid));
                                renderBatchModal();
                            });
                            chip.appendChild(removeBtn);
                        }
                        chips.appendChild(chip);
                    });

                    for (let i = 0; i < (m['external_' + teamKey] || 0); i++) {
                        const chip = document.createElement('span');
                        chip.className = 'batch-chip batch-chip-ext' + (m.isEditing ? ' batch-chip-removable' : '');
                        chip.textContent = '👤 +1';

                        if (m.isEditing) {
                            const removeBtn = document.createElement('button');
                            removeBtn.type = 'button';
                            removeBtn.className = 'batch-chip-remove';
                            removeBtn.textContent = '×';
                            removeBtn.title = 'Entfernen';
                            removeBtn.addEventListener('click', (e) => {
                                e.stopPropagation();
                                m['external_' + teamKey] = Math.max(0, (m['external_' + teamKey] || 0) - 1);
                                renderBatchModal();
                            });
                            chip.appendChild(removeBtn);
                        }
                        chips.appendChild(chip);
                    }

                    box.appendChild(teamName);
                    box.appendChild(chips);

                    if (m.isEditing) {
                        const editor = document.createElement('div');
                        editor.className = 'batch-team-editor';

                        const searchWrap = document.createElement('div');
                        searchWrap.className = 'batch-search-wrap';

                        const input = document.createElement('input');
                        input.type = 'text';
                        input.className = 'batch-search-input';
                        input.placeholder = trans.searchPlayer || 'Spieler suchen...';
                        input.autocomplete = 'off';

                        const dropdown = document.createElement('div');
                        dropdown.className = 'batch-search-dropdown';
                        dropdown.style.display = 'none';

                        function filterResults() {
                            const query = input.value.trim().toLowerCase();
                            dropdown.innerHTML = '';
                            if (!query) {
                                dropdown.style.display = 'none';
                                return;
                            }

                            const currentMatchPids = new Set([
                                ...(m.team_a || []),
                                ...(m.team_b || [])
                            ].map(String));

                            const matches = Object.keys(matchPlayers)
                                .filter(pid => !currentMatchPids.has(String(pid)))
                                .map(pid => ({
                                    pid,
                                    player: playerData(pid)
                                }))
                                .filter(({ player }) => {
                                    const aliases = (player.aliases || []).join(' ').toLowerCase();
                                    return aliases.includes(query);
                                });

                            if (matches.length === 0) {
                                const empty = document.createElement('div');
                                empty.className = 'batch-search-empty';
                                empty.textContent = trans.noPlayerFound || 'Kein Spieler gefunden';
                                dropdown.appendChild(empty);
                            } else {
                                matches.slice(0, 15).forEach(({ pid }) => {
                                    const item = document.createElement('div');
                                    item.className = 'batch-search-item';
                                    item.textContent = playerAlias(pid);
                                    item.addEventListener('click', () => {
                                        const pidNum = isNaN(parseInt(pid, 10)) ? pid : parseInt(pid, 10);
                                        m['team_' + teamKey].push(pidNum);
                                        input.value = '';
                                        dropdown.style.display = 'none';
                                        renderBatchModal();
                                    });
                                    dropdown.appendChild(item);
                                });
                            }
                            dropdown.style.display = 'block';
                        }

                        input.addEventListener('input', filterResults);
                        input.addEventListener('focus', () => {
                            if (input.value.trim()) filterResults();
                        });

                        document.addEventListener('click', (e) => {
                            if (!searchWrap.contains(e.target)) {
                                dropdown.style.display = 'none';
                            }
                        });

                        searchWrap.appendChild(input);
                        searchWrap.appendChild(dropdown);

                        const actionsDiv = document.createElement('div');
                        actionsDiv.className = 'batch-editor-actions';

                        const addGuestBtn = document.createElement('button');
                        addGuestBtn.type = 'button';
                        addGuestBtn.className = 'batch-btn-xs';
                        addGuestBtn.innerHTML = `👤 ${trans.addGuest || '+1 Gastspieler'}`;
                        addGuestBtn.title = 'Einen externen Gastspieler hinzufügen';
                        addGuestBtn.addEventListener('click', () => {
                            m['external_' + teamKey] = (m['external_' + teamKey] || 0) + 1;
                            renderBatchModal();
                        });

                        const addNewBtn = document.createElement('button');
                        addNewBtn.type = 'button';
                        addNewBtn.className = 'batch-btn-xs';
                        addNewBtn.innerHTML = `➕ ${trans.addNewPlayer || '+ Neuer Spieler'}`;
                        addNewBtn.title = 'Neuen Spieler anlegen oder externen Spieler auswählen';
                        addNewBtn.addEventListener('click', () => {
                            if (typeof window.openPlayerModal === 'function') {
                                window.openPlayerModal(teamKey, {
                                    match: m,
                                    team: teamKey,
                                    currentSearchQuery: input.value.trim(),
                                    onComplete: () => {
                                        renderBatchModal();
                                    }
                                });
                            }
                        });

                        actionsDiv.appendChild(addGuestBtn);
                        actionsDiv.appendChild(addNewBtn);

                        editor.appendChild(searchWrap);
                        editor.appendChild(actionsDiv);
                        box.appendChild(editor);
                    }

                    return box;
                }

                const teamABox = renderTeamBox('a');

                // Score section
                const scoreSec = document.createElement('div');
                scoreSec.className = 'batch-score-section';

                const scoreInputs = document.createElement('div');
                scoreInputs.className = 'batch-score-inputs';

                const inputA = document.createElement('input');
                inputA.type = 'number';
                inputA.min = '0';
                inputA.className = 'batch-score-input';
                inputA.value = m.goals_a !== undefined ? m.goals_a : 0;
                inputA.addEventListener('input', (e) => {
                    m.goals_a = parseInt(e.target.value, 10) || 0;
                });

                const divider = document.createElement('span');
                divider.className = 'batch-score-divider';
                divider.textContent = ':';

                const inputB = document.createElement('input');
                inputB.type = 'number';
                inputB.min = '0';
                inputB.className = 'batch-score-input';
                inputB.value = m.goals_b !== undefined ? m.goals_b : 0;
                inputB.addEventListener('input', (e) => {
                    m.goals_b = parseInt(e.target.value, 10) || 0;
                });

                scoreInputs.appendChild(inputA);
                scoreInputs.appendChild(divider);
                scoreInputs.appendChild(inputB);

                const scoreLabel = document.createElement('div');
                scoreLabel.className = 'muted';
                scoreLabel.style.fontSize = '11px';
                scoreLabel.textContent = trans.goalsLabel || 'Tore';

                scoreSec.appendChild(scoreInputs);
                scoreSec.appendChild(scoreLabel);

                const teamBBox = renderTeamBox('b');

                body.appendChild(teamABox);
                body.appendChild(scoreSec);
                body.appendChild(teamBBox);

                card.appendChild(body);
                batchContainer.appendChild(card);
            });
        }

        // Add another match for this evening
        batchAddBtn?.addEventListener('click', () => {
            if (currentBatchMatches.length === 0) return;
            const baseMatch = currentBatchMatches[0];
            currentBatchMatches.push({
                pitch: baseMatch.pitch,
                team_a: [...baseMatch.team_a],
                team_b: [...baseMatch.team_b],
                external_a: baseMatch.external_a,
                external_b: baseMatch.external_b,
                goals_a: baseMatch.goals_a !== undefined ? baseMatch.goals_a : 0,
                goals_b: baseMatch.goals_b !== undefined ? baseMatch.goals_b : 0,
                is_tournament: !!baseMatch.is_tournament,
            });
            renderBatchModal();
            setTimeout(() => {
                if (batchContainer) {
                    batchContainer.scrollTop = batchContainer.scrollHeight;
                }
            }, 50);
        });

        // Cancel button
        batchCancelBtn?.addEventListener('click', () => {
            if (batchModal) {
                batchModal.style.display = 'none';
            }
        });

        // Close on background click
        batchModal?.addEventListener('click', (e) => {
            if (e.target === batchModal) {
                batchModal.style.display = 'none';
            }
        });

        // Confirm batch save
        batchConfirmBtn?.addEventListener('click', async () => {
            if (currentBatchMatches.length === 0) return;

            // Validate all matches
            for (let i = 0; i < currentBatchMatches.length; i++) {
                const m = currentBatchMatches[i];
                if ((m.team_a.length + (m.external_a || 0) === 0) || (m.team_b.length + (m.external_b || 0) === 0)) {
                    if (batchError) {
                        batchError.textContent = `Spiel ${i + 1}: Beide Teams benötigen mindestens einen Spieler.`;
                        batchError.style.display = 'block';
                    }
                    return;
                }
                if (isNaN(m.goals_a) || m.goals_a < 0 || isNaN(m.goals_b) || m.goals_b < 0) {
                    if (batchError) {
                        batchError.textContent = `Spiel ${i + 1}: Bitte gültige Torergebnisse (≥ 0) eingeben.`;
                        batchError.style.display = 'block';
                    }
                    return;
                }
            }

            const origConfirmText = batchConfirmBtn.textContent;
            batchConfirmBtn.disabled = true;
            batchConfirmBtn.textContent = 'Speichern...';
            if (batchError) batchError.style.display = 'none';

            try {
                const payload = {
                    action: 'save_batch',
                    date: currentBatchDate,
                    matches: currentBatchMatches.map(m => ({
                        date: currentBatchDate,
                        pitch: m.pitch,
                        team_a: m.team_a,
                        team_b: m.team_b,
                        external_a: m.external_a || 0,
                        external_b: m.external_b || 0,
                        goals_a: m.goals_a,
                        goals_b: m.goals_b,
                        is_tournament: !!m.is_tournament,
                    }))
                };

                const response = await fetch('/match-center', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    body: JSON.stringify(payload)
                });

                const data = await response.json();
                if (response.ok && data.success) {
                    if (batchModal) batchModal.style.display = 'none';
                    if (saveMsg) {
                        saveMsg.textContent = data.message || `Match saved successfully and Glicko ratings updated!`;
                    }
                    saveModal.style.display = 'flex';

                    // Update next match ID badge if present
                    const nextBadge = document.querySelector('#enter-match strong');
                    if (nextBadge && data.next_match_id) {
                        nextBadge.textContent = data.next_match_id;
                    }
                } else {
                    if (batchError) {
                        batchError.textContent = data.error || 'Fehler beim Speichern der Spiele.';
                        batchError.style.display = 'block';
                    } else {
                        alert(data.error || 'Fehler beim Speichern der Spiele.');
                    }
                }
            } catch (err) {
                console.error('Error saving batch matches:', err);
                if (batchError) {
                    batchError.textContent = 'Netzwerkfehler beim Speichern.';
                    batchError.style.display = 'block';
                }
            } finally {
                batchConfirmBtn.disabled = false;
                batchConfirmBtn.textContent = origConfirmText;
            }
        });

        // Intercept matchForm submit / button click to open batchModal
        function handleOpenBatch(e) {
            if (e) {
                e.preventDefault();
                e.stopPropagation();
            }

            const teamAInputs = document.querySelectorAll('#list-a input[name="team_a"]');
            const teamBInputs = document.querySelectorAll('#list-b input[name="team_b"]');
            const extA = getExternalCount('a');
            const extB = getExternalCount('b');

            if ((teamAInputs.length + extA === 0) || (teamBInputs.length + extB === 0)) {
                alert('Both teams need at least one player.');
                return;
            }

            const dateInput = document.getElementById('match-date');
            currentBatchDate = dateInput?.value || new Date().toISOString().slice(0, 10);
            if (batchDateBadge) {
                batchDateBadge.textContent = `📅 ${currentBatchDate}`;
            }

            const pitchSelect = document.getElementById('pitch');
            const pitchVal = pitchSelect?.value || 'box';

            const scoreAInput = document.getElementById('score-a') || matchForm?.querySelector('input[name="goals_a"]');
            const scoreBInput = document.getElementById('score-b') || matchForm?.querySelector('input[name="goals_b"]');
            const parsedHiddenA = document.querySelector('input[name="parsed_goals_a"]');
            const parsedHiddenB = document.querySelector('input[name="parsed_goals_b"]');

            let parsedA = parseInt(scoreAInput?.value, 10);
            let parsedB = parseInt(scoreBInput?.value, 10);

            if ((isNaN(parsedA) || parsedA === 0) && parsedHiddenA && parsedHiddenA.value !== '') {
                const hA = parseInt(parsedHiddenA.value, 10);
                if (Number.isInteger(hA)) parsedA = hA;
            }
            if ((isNaN(parsedB) || parsedB === 0) && parsedHiddenB && parsedHiddenB.value !== '') {
                const hB = parseInt(parsedHiddenB.value, 10);
                if (Number.isInteger(hB)) parsedB = hB;
            }

            const goalsAVal = Number.isInteger(parsedA) ? parsedA : 0;
            const goalsBVal = Number.isInteger(parsedB) ? parsedB : 0;

            const teamAIds = Array.from(teamAInputs).map(inp => parseInt(inp.value, 10)).filter(Boolean);
            const teamBIds = Array.from(teamBInputs).map(inp => parseInt(inp.value, 10)).filter(Boolean);

            const isTournEl = document.getElementById('match-is-tournament');
            currentBatchMatches = [{
                pitch: pitchVal,
                team_a: teamAIds,
                team_b: teamBIds,
                external_a: extA,
                external_b: extB,
                goals_a: goalsAVal,
                goals_b: goalsBVal,
                is_tournament: !!(isTournEl && isTournEl.checked),
            }];

            renderBatchModal();

            if (batchModal) {
                batchModal.style.display = 'flex';
            }
        }

        const openBatchBtn = document.getElementById('btn-open-batch-modal');
        openBatchBtn?.addEventListener('click', handleOpenBatch);
        matchForm.addEventListener('submit', handleOpenBatch);

        window.setMatchFormTeams = function(teamAIds, teamBIds, opts) {
            opts = opts || {};
            if (opts.date) {
                const dateEl = document.getElementById('match-date');
                if (dateEl) dateEl.value = opts.date;
            }
            if (opts.pitch) {
                const pitchEl = document.getElementById('pitch');
                if (pitchEl) pitchEl.value = opts.pitch;
            }
            if (opts.is_tournament !== undefined) {
                const tournEl = document.getElementById('match-is-tournament');
                if (tournEl) tournEl.checked = !!opts.is_tournament;
            }
            [['a', teamAIds || []], ['b', teamBIds || []]].forEach(([side, pids]) => {
                const list = document.getElementById(`list-${side}`);
                if (!list) return;
                list.innerHTML = '';
                setExternalCount(side, 0);
                pids.forEach(pid => addTeamPlayer(side, parseInt(pid, 10)));
                updateCount(side);
            });
        };

        window.openBatchModalWithMatches = function(matchesList, opts) {
            opts = opts || {};
            if (!Array.isArray(matchesList) || matchesList.length === 0) return;
            const dateInput = document.getElementById('match-date');
            currentBatchDate = opts.date || dateInput?.value || new Date().toISOString().slice(0, 10);
            if (dateInput && opts.date) dateInput.value = opts.date;
            if (batchDateBadge) {
                batchDateBadge.textContent = currentBatchDate;
            }
            if (batchError) {
                batchError.style.display = 'none';
                batchError.textContent = '';
            }
            currentBatchMatches = matchesList.map(m => ({
                pitch: m.pitch || 'box',
                label_a: m.label_a || 'Team A',
                label_b: m.label_b || 'Team B',
                team_a: (m.team_a || []).map(p => parseInt(p, 10)),
                team_b: (m.team_b || []).map(p => parseInt(p, 10)),
                external_a: m.external_a || 0,
                external_b: m.external_b || 0,
                goals_a: m.goals_a !== undefined ? m.goals_a : 0,
                goals_b: m.goals_b !== undefined ? m.goals_b : 0,
                is_tournament: !!m.is_tournament,
            }));
            renderBatchModal();
            if (batchModal) {
                batchModal.style.display = 'flex';
            }
        };
    }


    // ------------------------------------------------------------
    // Future Date Easter Egg Modal
    // ------------------------------------------------------------

    function initFutureDateModal() {
        const dateInput = document.getElementById('match-date');
        const futureModal = document.getElementById('future-date-modal');
        const confirmBtn = document.getElementById('future-confirm');
        const resetBtn = document.getElementById('future-reset');

        if (!dateInput || !futureModal) {
            return;
        }

        function getTodayString() {
            const today = new Date();
            const year = today.getFullYear();
            const month = String(today.getMonth() + 1).padStart(2, '0');
            const day = String(today.getDate()).padStart(2, '0');
            return `${year}-${month}-${day}`;
        }

        dateInput.addEventListener('change', () => {
            const selected = dateInput.value;
            const todayStr = getTodayString();

            if (selected && selected > todayStr) {
                futureModal.style.display = 'flex';
            }
        });

        confirmBtn?.addEventListener('click', () => {
            futureModal.style.display = 'none';
        });

        resetBtn?.addEventListener('click', () => {
            dateInput.value = getTodayString();
            futureModal.style.display = 'none';
        });
    }


    // ------------------------------------------------------------
    // Apply Current Planner Event to Matchmaker
    // ------------------------------------------------------------
    function initApplyCurrentPlanner() {
        // Synchronize card highlight whenever any player checkbox changes
        document.addEventListener('change', (e) => {
            if (e.target && e.target.matches('input[type="checkbox"][name="players"]')) {
                const card = e.target.closest('.player');
                if (card) {
                    card.classList.toggle('selected-planner-player', e.target.checked);
                }
            }
        });

        const btn = document.getElementById('apply-current-event-btn');
        if (!btn) return;

        btn.addEventListener('click', (e) => {
            if (typeof window.handleApplyCurrentPlannerClick === 'function' || typeof handleApplyCurrentPlannerClick === 'function') {
                const handler = (typeof window.handleApplyCurrentPlannerClick === 'function') ? window.handleApplyCurrentPlannerClick : handleApplyCurrentPlannerClick;
                const result = handler(e);
                if (result === false && e) {
                    e.preventDefault();
                }
                return;
            }

            try {
                const raw = btn.getAttribute('data-player-ids') || (btn.dataset ? btn.dataset.playerIds : null);
                if (!raw) return;
                const pids = JSON.parse(raw).map(String);
                const checkboxes = document.querySelectorAll('input[type="checkbox"][name="players"]');

                let matchedCount = 0;
                checkboxes.forEach(cb => {
                    const isMatched = pids.includes(String(cb.value));
                    cb.checked = isMatched;
                    const parentCard = cb.closest('.player');
                    if (parentCard) {
                        parentCard.classList.toggle('selected-planner-player', isMatched);
                    }
                    if (isMatched) {
                        matchedCount++;
                    }
                });

                const feedback = document.getElementById('apply-planner-feedback');
                if (feedback) {
                    feedback.style.display = 'inline-flex';
                    feedback.textContent = `✓ ${matchedCount} Spieler markiert`;
                    setTimeout(() => {
                        feedback.style.display = 'none';
                    }, 4000);
                }

                if (e) {
                    e.preventDefault();
                }
            } catch (err) {
                console.error('Failed to apply planner event:', err);
            }
        });
    }

    initTeamEditor();
    initParserImagePaste();
    initConflictModal();
    initAddPlayerModal();
    initGeneratedTeamTransfer();
    initMatchSaveForm();
    initFutureDateModal();
    initApplyCurrentPlanner();

    window.copyRB48TeamsImage = function(teamsData, feedbackEl) {
        if (!Array.isArray(teamsData) || teamsData.length === 0) return;

        function setFeedback(msg, color) {
            if (!feedbackEl) return;
            feedbackEl.textContent = msg;
            feedbackEl.style.color = color || '#88ff88';
            feedbackEl.style.display = 'inline';
            clearTimeout(feedbackEl._hideTimer);
            feedbackEl._hideTimer = setTimeout(() => {
                feedbackEl.style.display = 'none';
            }, 3500);
        }

        const scale = 2;
        const cols = teamsData.length <= 2 ? teamsData.length : Math.min(teamsData.length, 3);
        const rows = Math.ceil(teamsData.length / cols);
        const colW = 240;
        const padX = 24;
        const padY = 22;
        const gapX = 20;
        const gapY = 20;
        const headerH = 42;
        const lineH = 26;
        const teamHeaderH = 34;

        // Compute row heights based on max players per row
        const rowHeights = [];
        for (let r = 0; r < rows; r++) {
            let maxP = 1;
            for (let c = 0; c < cols; c++) {
                const t = teamsData[r * cols + c];
                if (t && Array.isArray(t.players)) {
                    maxP = Math.max(maxP, t.players.length);
                }
            }
            rowHeights.push(teamHeaderH + maxP * lineH + 18);
        }

        const width = padX * 2 + cols * colW + (cols - 1) * gapX;
        const height = padY * 2 + headerH + rowHeights.reduce((a, b) => a + b, 0) + (rows - 1) * gapY;

        const canvas = document.createElement('canvas');
        canvas.width = width * scale;
        canvas.height = height * scale;
        const ctx = canvas.getContext('2d');
        ctx.scale(scale, scale);

        // Background
        ctx.fillStyle = '#140b28';
        ctx.fillRect(0, 0, width, height);

        // Outer border
        ctx.strokeStyle = '#7B52C5';
        ctx.lineWidth = 2;
        ctx.strokeRect(1, 1, width - 2, height - 2);

        // Title
        ctx.fillStyle = '#80deea';
        ctx.font = 'bold 17px system-ui, -apple-system, Segoe UI, Roboto, sans-serif';
        ctx.fillText('⚽ RB48 Teams', padX, padY + 18);

        let currY = padY + headerH;
        for (let r = 0; r < rows; r++) {
            const boxH = rowHeights[r];
            for (let c = 0; c < cols; c++) {
                const tIdx = r * cols + c;
                const team = teamsData[tIdx];
                if (!team) continue;

                const x = padX + c * (colW + gapX);
                const y = currY;

                // Team card background
                ctx.fillStyle = 'rgba(255, 255, 255, 0.05)';
                ctx.fillRect(x, y, colW, boxH);
                ctx.strokeStyle = 'rgba(128, 222, 234, 0.35)';
                ctx.lineWidth = 1;
                ctx.strokeRect(x, y, colW, boxH);

                // Team label
                ctx.fillStyle = '#ffffff';
                ctx.font = 'bold 15px system-ui, -apple-system, Segoe UI, Roboto, sans-serif';
                ctx.fillText(String(team.label || ('Team ' + (tIdx + 1))), x + 14, y + 23);

                // Divider line
                ctx.strokeStyle = 'rgba(255, 255, 255, 0.14)';
                ctx.beginPath();
                ctx.moveTo(x + 12, y + 32);
                ctx.lineTo(x + colW - 12, y + 32);
                ctx.stroke();

                // Player names ONLY (no positions, no ratings)
                ctx.fillStyle = '#e8e4f3';
                ctx.font = '14px system-ui, -apple-system, Segoe UI, Roboto, sans-serif';
                (team.players || []).forEach((name, pIdx) => {
                    ctx.fillText(String(name), x + 14, y + 54 + pIdx * lineH, colW - 28);
                });
            }
            currY += boxH + gapY;
        }

        canvas.toBlob(async (blob) => {
            if (!blob) {
                setFeedback('Fehler beim Erzeugen des Bildes.', '#ff9999');
                return;
            }
            try {
                if (navigator.clipboard && window.ClipboardItem) {
                    await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })]);
                    setFeedback('✓ Bild in Zwischenablage kopiert!', '#88ff88');
                    return;
                }
            } catch (err) {
                console.warn('Clipboard image write failed, falling back to download:', err);
            }
            // Fallback download
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = 'rb48-teams.png';
            document.body.appendChild(a);
            a.click();
            a.remove();
            URL.revokeObjectURL(url);
            setFeedback('✓ PNG heruntergeladen!', '#80deea');
        }, 'image/png');
    };

})();
