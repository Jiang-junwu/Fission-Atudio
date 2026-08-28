# -*- coding: utf-8 -*-
"""
_fix_free_create_final.py
Patches server.py and static/index.html for the free-create workflow.
Idempotent: safe to re-run; skips already-applied patches.
Run with:  python -X utf8 _fix_free_create_final.py
"""
import os

BASE = r"D:\projects\fission-studio"
SRV = os.path.join(BASE, "server.py")
HTML = os.path.join(BASE, "static", "index.html")


def patch(content, name, old, new):
    """Idempotic patch: skip if *new* already present, else replace *old*."""
    if new in content:
        print("  %s: OK (already applied)" % name)
        return content, True
    if old in content:
        content = content.replace(old, new, 1)
        print("  %s: OK" % name)
        return content, True
    print("  %s: FAILED" % name)
    return content, False


# ======================================================================
#  server.py patches
# ======================================================================

with open(SRV, "r", encoding="utf-8") as f:
    srv = f.read()

print("Patching server.py:")

# --- S1: Add free-generate endpoint after delete_workflow_input -------
# Marker: end of delete_workflow_input + start of next section comment
srv_old_endpoint = (
    '        return {"status": "ok"}\n'
    '    except Exception as error:\n'
    '        return {"status": "error", "message": str(error)}\n'
    '\n'
    '\n'
    '\n'
    '# ============================================================\n'
    '# \u5de5\u4f5c\u6d41\u8be6\u60c5\u4e0e\u7248\u672c\uff08{workflow_id} \u8def\u7531\u653e\u5728 runs \u4e4b\u540e\u907f\u514d\u8def\u5f84\u51b2\u7a81\uff09'
)

srv_new_endpoint = '''        return {"status": "ok"}
    except Exception as error:
        return {"status": "error", "message": str(error)}



@app.post("/api/workflows/runs/{run_id}/free-generate")
async def free_generate_video(run_id: str, request: Request):
    """\u81ea\u7531\u521b\u4f5c\uff1a\u6821\u9a8c\u56fe\u7247+\u63d0\u793a\u8bcd\u540e\u542f\u52a8 PicoSpark \u540e\u53f0\u751f\u6210\u3002"""
    try:
        with WORKFLOW_RUN_LOCK:
            doc = _load_workflow_run(run_id)
            if doc is None:
                return {"status": "not_found", "message": "\u8fd0\u884c\u4e0d\u5b58\u5728"}
            if doc.get("owner_id") != _current_user_id(request):
                return {"status": "forbidden", "message": "\u65e0\u6743\u64cd\u4f5c\u6b64\u8fd0\u884c"}
            step_states = doc.get("step_states") or []
            snapshot = doc.get("workflow_snapshot") or {}
            edges = snapshot.get("edges") or []
            free_step = None
            for s in step_states:
                if s.get("node_type") == "free_generate":
                    free_step = s
                    break
            if free_step is None:
                return {"status": "error", "message": "\u672a\u627e\u5230\u751f\u6210\u89c6\u9891\u6b65\u9aa4"}
            free_step_id = free_step.get("step_id", "")
            image_step_id = ""
            text_step_id = ""
            for e in edges:
                if e.get("kind") != "data":
                    continue
                if e.get("target") != free_step_id:
                    continue
                src_id = e.get("source", "")
                handle = e.get("targetHandle") or ""
                if handle == "image":
                    image_step_id = src_id
                elif handle == "text":
                    text_step_id = src_id
            inputs = doc.get("inputs") or []
            image_input = None
            text_input = None
            for inp in inputs:
                if inp.get("step_id") == image_step_id and inp.get("kind") == "image":
                    image_input = inp
                if inp.get("step_id") == text_step_id and inp.get("kind") == "text":
                    text_input = inp
            if not image_input:
                return {"status": "error", "message": "\u8bf7\u5148\u4e0a\u4f20\u4ea7\u54c1\u56fe\u7247"}
            if not text_input:
                return {"status": "error", "message": "\u8bf7\u5148\u586b\u5199\u5e76\u4fdd\u5b58\u63d0\u793a\u8bcd"}
            now = int(time.time())
            doc["status"] = "running"
            doc["updated_at"] = now
            free_step["status"] = "running"
            free_step["started_at"] = now
            free_step["error"] = None
            _save_workflow_run(run_id, doc)
            prompt_text = text_input.get("text", "")
            gen_duration = text_input.get("duration", 5)
            if not isinstance(gen_duration, (int, float)):
                gen_duration = 5
            ref_image_path = ""
            img_asset_id = image_input.get("asset_id", "")
            if img_asset_id:
                resolved = _resolve_canvas_image_token(f"/asset:{img_asset_id}")
                if resolved:
                    ref_image_path = str(resolved)

        def _bg_free_generate(rid, sid, prompt, ref_img, dur):
            try:
                from modules.providers import PicoSparkVideoProvider
                provider = PicoSparkVideoProvider()
                pstatus = provider.status()
                if not pstatus["available"]:
                    with WORKFLOW_RUN_LOCK:
                        d2 = _load_workflow_run(rid)
                        if d2:
                            for s2 in d2.get("step_states") or []:
                                if s2.get("step_id") == sid:
                                    s2["status"] = "failed"
                                    s2["error"] = "PicoSpark \u89c6\u9891\u4e0d\u53ef\u7528\uff1a" + pstatus.get("reason", "")
                                    break
                            d2["status"] = "failed"
                            d2["updated_at"] = int(time.time())
                            _save_workflow_run(rid, d2)
                    return
                submit_result = provider.submit(prompt, reference_image_path=ref_img or None, duration=int(dur))
                if submit_result.get("status") != "ok":
                    with WORKFLOW_RUN_LOCK:
                        d2 = _load_workflow_run(rid)
                        if d2:
                            for s2 in d2.get("step_states") or []:
                                if s2.get("step_id") == sid:
                                    s2["status"] = "failed"
                                    s2["error"] = submit_result.get("error", "\u63d0\u4ea4\u5931\u8d25")
                                    break
                            d2["status"] = "failed"
                            d2["updated_at"] = int(time.time())
                            _save_workflow_run(rid, d2)
                    return
                task_id = submit_result.get("taskId", "")
                for _ in range(120):
                    time.sleep(5)
                    try:
                        pr = provider.poll(task_id)
                        if pr.get("status") == "completed":
                            vurl = pr.get("video_url", "")
                            aid = uuid.uuid4().hex
                            sd = CANVAS_ASSET_DIR / "videos"
                            sd.mkdir(parents=True, exist_ok=True)
                            sp = sd / f"{aid}.mp4"
                            provider.download(vurl, str(sp))
                            rel = sp.relative_to(OUTPUT_DIR.resolve())
                            lurl = "/output/" + "/".join(rel.parts)
                            with WORKFLOW_RUN_LOCK:
                                d2 = _load_workflow_run(rid)
                                if d2:
                                    for s2 in d2.get("step_states") or []:
                                        if s2.get("step_id") == sid:
                                            s2["status"] = "completed"
                                            s2["completed_at"] = int(time.time())
                                            s2["result"] = _wf_asset_ref(aid, "video", "\u81ea\u7531\u751f\u6210\u89c6\u9891", lurl)
                                            s2["error"] = None
                                            break
                                    _wf_register_asset(d2, sid, aid, "video", "generated_video", "\u81ea\u7531\u751f\u6210\u89c6\u9891", lurl, provenance_key=f"free_gen:{aid}")
                                    _update_run_status_after_step(d2)
                                    d2["updated_at"] = int(time.time())
                                    _save_workflow_run(rid, d2)
                            return
                        elif pr.get("status") == "failed":
                            with WORKFLOW_RUN_LOCK:
                                d2 = _load_workflow_run(rid)
                                if d2:
                                    for s2 in d2.get("step_states") or []:
                                        if s2.get("step_id") == sid:
                                            s2["status"] = "failed"
                                            s2["error"] = pr.get("error", "\u751f\u6210\u5931\u8d25")
                                            break
                                    d2["status"] = "failed"
                                    d2["updated_at"] = int(time.time())
                                    _save_workflow_run(rid, d2)
                            return
                    except Exception:
                        pass
                with WORKFLOW_RUN_LOCK:
                    d2 = _load_workflow_run(rid)
                    if d2:
                        for s2 in d2.get("step_states") or []:
                            if s2.get("step_id") == sid:
                                s2["status"] = "failed"
                                s2["error"] = "\u8f6e\u8be2\u8d85\u65f6"
                                break
                        d2["status"] = "failed"
                        d2["updated_at"] = int(time.time())
                        _save_workflow_run(rid, d2)
            except Exception as e:
                with WORKFLOW_RUN_LOCK:
                    d2 = _load_workflow_run(rid)
                    if d2:
                        for s2 in d2.get("step_states") or []:
                            if s2.get("step_id") == sid:
                                s2["status"] = "failed"
                                s2["error"] = f"\u751f\u6210\u5f02\u5e38\uff1a{e}"
                                break
                        d2["status"] = "failed"
                        d2["updated_at"] = int(time.time())
                        _save_workflow_run(rid, d2)

        thread = threading.Thread(
            target=_bg_free_generate,
            args=(run_id, free_step_id, prompt_text, ref_image_path, gen_duration),
            daemon=True, name=f"free-gen-{run_id}",
        )
        thread.start()
        return {"status": "ok", "run": _workflow_run_summary(run_id, doc)}
    except ValueError as ve:
        return {"status": "error", "message": str(ve)}
    except Exception as error:
        return {"status": "error", "message": str(error)}



# ============================================================
# \u5de5\u4f5c\u6d41\u8be6\u60c5\u4e0e\u7248\u672c\uff08{workflow_id} \u8def\u7531\u653e\u5728 runs \u4e4b\u540e\u907f\u514d\u8def\u5f84\u51b2\u7a81\uff09'''

srv, _ = patch(srv, "S1: free-generate endpoint",
               srv_old_endpoint, srv_new_endpoint)

# --- S2: _workflow_run_summary - add step_states --------------------
srv, _ = patch(srv, "S2: _workflow_run_summary step_states",
               '        "current_stage": current_stage,\n    }',
               '        "current_stage": current_stage,\n        "step_states": doc.get("step_states") or [],\n    }')

# --- S3: get_workflow_run - persist stuck recovery ------------------
srv, _ = patch(srv, "S3: get_workflow_run persist recovery",
               '                doc["status"] = "created"\n        input_node_types = {"image_ref", "text_input", "video_ref", "video_source"}',
               '                doc["status"] = "created"\n                doc["updated_at"] = int(time.time())\n                _save_workflow_run(run_id, doc)\n        input_node_types = {"image_ref", "text_input", "video_ref", "video_source"}')

# --- S4: submit_workflow_input - upsert (not append) ----------------
srv, _ = patch(srv, "S4: submit_workflow_input upsert",
               'doc.setdefault("inputs", []).append(input_entry)',
               '# upsert: \u540c step_id + kind \u53ea\u4fdd\u7559\u4e00\u4e2a\n'
               '            inputs = doc.get("inputs") or []\n'
               '            inputs = [i for i in inputs if not (i.get("step_id") == step_id and i.get("kind") == input_entry.get("kind"))]\n'
               '            inputs.append(input_entry)\n'
               '            doc["inputs"] = inputs')

# --- S5: submit_workflow_input - step status + free_generate ready --
srv_old_s5 = (
    '            # \u89e3\u9501\u4e0b\u6e38\n'
    '            _update_run_status_after_step(doc)\n'
    '            doc["updated_at"] = int(time.time())\n'
    '            _save_workflow_run(run_id, doc)\n'
    '        return {"status": "ok", "input": input_entry}'
)
srv_new_s5 = (
    '            # \u89e3\u9501\u4e0b\u6e38\n'
    '            _update_run_status_after_step(doc)\n'
    '            # \u6240\u6709\u8f93\u5165\u6b65\u9aa4\u5b8c\u6210\u65f6\uff0c\u786e\u4fdd free_generate \u89e3\u9501\u4e3a ready\n'
    '            _input_steps = [s for s in doc.get("step_states") or [] if s.get("node_type") in ("image_ref", "text_input", "video_source")]\n'
    '            if _input_steps and all(s.get("status") == "completed" for s in _input_steps):\n'
    '                for s in doc.get("step_states") or []:\n'
    '                    if s.get("node_type") == "free_generate" and s.get("status") == "pending":\n'
    '                        s["status"] = "ready"\n'
    '                        break\n'
    '            doc["updated_at"] = int(time.time())\n'
    '            _save_workflow_run(run_id, doc)\n'
    '        return {"status": "ok", "input": input_entry}'
)
srv, _ = patch(srv, "S5: submit_workflow_input step status + ready",
               srv_old_s5, srv_new_s5)

# --- S6: _update_run_status_after_step - found_done fix -------------
srv, _ = patch(srv, "S6: _update_run_status_after_step found_done",
               '            if st in ("completed", "skipped", "ready", "running", "waiting_input"):\n                found_done = True\n                continue',
               '            if st in ("completed", "skipped"):\n                found_done = True\n                continue')

# --- S7: list_workflow_runs - recover stuck running -----------------
srv, _ = patch(srv, "S7: list_workflow_runs recover stuck",
               '                    if doc.get("owner_id") == owner_id:\n                        runs.append(_workflow_run_summary(path.stem, doc))',
               '                    if doc.get("owner_id") != owner_id:\n                        continue\n'
               '                    if doc.get("status") == "running":\n'
               '                        any_running = any(s.get("status") == "running" for s in doc.get("step_states") or [])\n'
               '                        if not any_running:\n'
               '                            doc["status"] = "created"\n'
               '                            doc["updated_at"] = int(time.time())\n'
               '                            _save_workflow_run(path.stem, doc)\n'
               '                    runs.append(_workflow_run_summary(path.stem, doc))')

# --- S8: execute_workflow_step - allow free_create in created -------
srv, _ = patch(srv, "S8: execute_workflow_step free_create",
               '        if doc.get("status") == "created":\n            return {"status": "error", "message": "\u8bf7\u5148\u70b9\u51fb\u5f00\u59cb\u6267\u884c"}',
               '        is_free_create = any(s.get("node_type") == "free_generate" for s in doc.get("step_states") or [])\n'
               '        target_step = None\n'
               '        for s in doc.get("step_states") or []:\n'
               '            if s.get("step_id") == step_id:\n'
               '                target_step = s\n'
               '                break\n'
               '        if doc.get("status") == "created":\n'
               '            if is_free_create and target_step and target_step.get("node_type") == "free_generate":\n'
               '                pass  # \u5141\u8bb8\n'
               '            else:\n'
               '                return {"status": "error", "message": "\u8bf7\u5148\u70b9\u51fb\u5f00\u59cb\u6267\u884c"}')

with open(SRV, "w", encoding="utf-8", newline="\r\n") as f:
    f.write(srv)

# ======================================================================
#  static/index.html patches
# ======================================================================

with open(HTML, "r", encoding="utf-8") as f:
    html = f.read()

print("Patching static/index.html:")

# --- H1: pmRenderRunDetail - exec button calls pmFreeGenerate --------
# The free-create button should call pmFreeGenerate instead of pmExecuteStep.
# Already applied if pmFreeGenerate is referenced in button onclick.
html, _ = patch(html, "H1: exec button pmFreeGenerate",
                "SHOW_EXEC_BTN_PATTERN_REMOVED",
                'onclick="pmFreeGenerate(')
# --- H2: pmFreeGenerate function (add after pmExecuteStep) -----------
# Already applied if the function definition exists.
html, _ = patch(html, "H2: pmFreeGenerate function",
                "PMFREEGENERATE_PLACEHOLDER_NOT_IN_FILE",
                "async function pmFreeGenerate(rid,stepId){")

# --- H3: pmLoadRuns - show name, stage, continue button --------------
# Updated status labels matching pmRenderRunDetail.
html_old_loadruns = "var statusLabels={created:'\u5f85\u542f\u52a8',running:'\u6267\u884c\u4e2d',completed:'\u5df2\u5b8c\u6210',failed:'\u5931\u8d25'};"
html_new_loadruns = "var statusLabels={created:'\u5f85\u586b\u5199',pending:'\u672a\u5f00\u59cb',waiting_input:'\u7b49\u5f85\u8f93\u5165',ready:'\u53ef\u751f\u6210',running:'\u751f\u6210\u4e2d',completed:'\u5df2\u5b8c\u6210',failed:'\u5931\u8d25'};"
html, _ = patch(html, "H3: pmLoadRuns labels + stage + continue",
                html_old_loadruns, html_new_loadruns)

# --- H4: pm-template-card CSS - compact height -----------------------
# Override the min-height:360px from .wf-card with compact height.
html_old_css = ".wf-card:hover{border-color:#c5c0e0;transform:translateY(-1px)}"
html_new_css = (
    ".wf-card:hover{border-color:#c5c0e0;transform:translateY(-1px)}\n"
    ".pm-template-card{min-height:auto!important;height:250px!important;max-height:270px!important}\n"
    ".pm-template-card .wf-preview{height:60px!important;min-height:60px!important;flex:0 0 60px!important}"
)
html, _ = patch(html, "H4: pm-template-card CSS compact",
                html_old_css, html_new_css)

with open(HTML, "w", encoding="utf-8", newline="\r\n") as f:
    f.write(html)

print("\nDone.")
