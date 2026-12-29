export const CSS = `
.pl-gallery-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px}
.pl-generation{border:1px solid var(--pl-line);border-radius:6px;padding:8px;min-width:0;display:flex;flex-direction:column;gap:6px}
.pl-generation-preview{height:150px;display:flex;align-items:center;justify-content:center;background:var(--pl-panel)}
.pl-generation-preview img{max-width:100%;max-height:150px;object-fit:contain}
.pl-player{max-width:100%;max-height:65vh;object-fit:contain}
.pl-root> .pl-row{flex-shrink:0}

.pl-root,.pl-modal{--pl-fg:var(--fg-color,#ddd);--pl-dim:var(--descrip-text,#9b9b9b);--pl-line:var(--border-color,#4b4b4b);
  --pl-field:var(--comfy-input-bg,#2b2b2b);--pl-panel:var(--comfy-menu-bg,#1f1f1f);--pl-accent:var(--p-primary-color,#4f8fe8);
  color:var(--pl-fg);font-size:13px;line-height:1.45}
.pl-root *,.pl-modal *{box-sizing:border-box}
.pl-root{display:flex;flex-direction:column;gap:8px;height:100%;min-height:0;padding:10px}
.pl-row{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.pl-row.end{justify-content:flex-end}
.pl-input{flex:1;min-width:0;background:var(--pl-field);color:var(--pl-fg);border:1px solid var(--pl-line);border-radius:5px;padding:6px 8px;font:inherit}
.pl-input:focus-visible,.pl-btn:focus-visible,.pl-chip:focus-visible,.pl-head:focus-visible{outline:2px solid var(--pl-accent);outline-offset:1px}
.pl-sort{flex:none}
.pl-area{resize:vertical}
.pl-chips{display:flex;flex-wrap:wrap;gap:4px}
.pl-chip{background:transparent;color:var(--pl-dim);border:1px solid var(--pl-line);border-radius:999px;padding:2px 10px;font:inherit;cursor:pointer}
.pl-chip.on{background:var(--pl-accent);border-color:var(--pl-accent);color:#fff}
.pl-btn{background:var(--pl-field);color:var(--pl-fg);border:1px solid var(--pl-line);border-radius:5px;padding:5px 10px;font:inherit;cursor:pointer;white-space:nowrap}
.pl-btn:hover{border-color:var(--pl-accent)}
.pl-btn:disabled{opacity:.5;cursor:default}
.pl-btn.primary{background:var(--pl-accent);border-color:var(--pl-accent);color:#fff}
.pl-btn.small{padding:2px 8px;font-size:12px}
.pl-btn.danger:hover{border-color:#d9534f;color:#ef7b77}
.pl-list{flex:1;min-height:0;overflow:auto;display:flex;flex-direction:column;gap:6px;padding-right:2px}
.pl-list.view-grid,.pl-list.view-tile{display:grid;align-content:start}
.pl-list.view-grid{grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:8px}
.pl-list.view-tile{grid-template-columns:repeat(auto-fill,minmax(136px,1fr));gap:6px}
.pl-list.view-grid .pl-empty,.pl-list.view-tile .pl-empty,.pl-list.view-grid .pl-card.open,.pl-list.view-tile .pl-card.open{grid-column:1 / -1}
.pl-list.view-grid .pl-card:not(.open) .pl-head{flex-direction:column;gap:6px}
.pl-list.view-grid .pl-card:not(.open) .pl-thumb{width:100%;height:150px}
.pl-list.view-grid .pl-card:not(.open) .pl-side{flex-direction:row;justify-content:space-between;align-items:center}
.pl-list.view-tile .pl-card:not(.open) .pl-head{position:relative;flex-direction:column;gap:4px;padding:4px}
.pl-list.view-tile .pl-card:not(.open) .pl-head input[type="checkbox"]{position:absolute;top:8px;left:8px;z-index:1}
.pl-list.view-tile .pl-card:not(.open) .pl-thumb{width:100%;height:124px}
.pl-list.view-tile .pl-card:not(.open) .pl-clamp,.pl-list.view-tile .pl-card:not(.open) .pl-tags,.pl-list.view-tile .pl-card:not(.open) .pl-btn{display:none}
.pl-list.view-tile .pl-card:not(.open) .pl-title{font-size:12px}
.pl-list.view-tile .pl-card:not(.open) .pl-side{position:absolute;top:6px;right:6px;z-index:1;flex-direction:row}
.pl-list.view-tile .pl-card:not(.open) .pl-star{text-shadow:0 1px 2px rgba(0,0,0,.85)}
.pl-view-switch{display:inline-flex;border:1px solid var(--pl-line);border-radius:5px;overflow:hidden;flex:none}
.pl-view-switch .pl-btn{border:0;border-radius:0;padding:4px 8px;font-size:12px}
.pl-view-switch .pl-btn+.pl-btn{border-left:1px solid var(--pl-line)}
.pl-view-switch .pl-btn.on{background:var(--pl-accent);color:#fff}
.pl-empty{padding:24px 12px;text-align:center;color:var(--pl-dim)}
.pl-card{border:1px solid var(--pl-line);border-radius:6px;background:var(--pl-field);flex:none}
.pl-card.open{border-color:var(--pl-accent)}
.pl-card.pl-focus{outline:2px solid var(--pl-accent);outline-offset:1px}
.pl-head{display:flex;gap:10px;padding:8px;cursor:pointer}
.pl-thumb{width:56px;height:56px;border-radius:4px;object-fit:cover;flex:none;background:var(--pl-panel)}
.pl-thumb.empty{display:flex;align-items:center;justify-content:center;color:var(--pl-dim);font-size:11px;border:1px dashed var(--pl-line)}
.pl-main{flex:1;min-width:0}
.pl-title{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pl-clamp{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;word-break:break-word}
.pl-clamp.dim{-webkit-line-clamp:2;color:var(--pl-dim)}
.pl-side{display:flex;flex-direction:column;align-items:flex-end;gap:4px;flex:none}
.pl-star{background:none;border:0;color:var(--pl-dim);font-size:17px;line-height:1;cursor:pointer;padding:0 2px}
.pl-star.on{color:#e8b43c}
.pl-tags{display:flex;flex-wrap:wrap;gap:4px;align-items:center;margin-top:3px}
.pl-tag{border:1px solid var(--pl-line);border-radius:4px;padding:0 6px;font-size:12px;color:var(--pl-dim);background:transparent;font-family:inherit}
.pl-tag.link{cursor:pointer}
.pl-tag.link:hover{border-color:var(--pl-accent);color:var(--pl-fg)}
.pl-dim{color:var(--pl-dim);font-size:12px}
.pl-body{border-top:1px solid var(--pl-line);padding:8px;display:flex;flex-direction:column;gap:10px}
.pl-block-head{display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:3px;flex-wrap:wrap}
.pl-btns{display:flex;gap:4px}
.pl-label{font-weight:600}
.pl-pre{white-space:pre-wrap;word-break:break-word;background:var(--pl-panel);border:1px solid var(--pl-line);border-radius:4px;padding:6px 8px;max-height:220px;overflow:auto;user-select:text;cursor:text}
.pl-notes{color:var(--pl-dim);white-space:pre-wrap}
.pl-files{display:flex;flex-direction:column;gap:1px}
.pl-file{font-size:12px;color:var(--pl-accent);word-break:break-all;text-decoration:none}
.pl-file:hover{text-decoration:underline}
.pl-file.gone{color:var(--pl-dim);text-decoration:line-through}
.pl-foot{display:flex;justify-content:space-between;align-items:center;min-height:24px}
.pl-overlay{position:fixed;inset:0;z-index:10000;background:rgba(0,0,0,.55);display:flex;align-items:center;justify-content:center}
.pl-modal{background:var(--pl-panel);border:1px solid var(--pl-line);border-radius:8px;display:flex;flex-direction:column;max-width:94vw;max-height:90vh;overflow:hidden}
.pl-modal.pl-library{width:min(880px,94vw);height:min(780px,88vh)}
.pl-modal.pl-narrow{width:min(560px,94vw);overflow:auto}
.pl-modal-head{display:flex;justify-content:space-between;align-items:center;padding:10px 12px;border-bottom:1px solid var(--pl-line)}
.pl-modal.pl-library .pl-root{flex:1}
.pl-editor{display:flex;flex-direction:column;gap:10px;padding:14px}
.pl-field{display:flex;flex-direction:column;gap:3px}
.pl-toast{position:fixed;left:50%;bottom:28px;transform:translate(-50%,12px);z-index:10001;background:var(--comfy-menu-bg,#222);color:var(--fg-color,#eee);border:1px solid var(--border-color,#555);border-left:4px solid #4f8fe8;border-radius:6px;padding:8px 14px;opacity:0;pointer-events:none;transition:opacity .15s,transform .15s;font-size:13px}
.pl-toast[data-kind=warn]{border-left-color:#e8b43c}
.pl-toast[data-kind=error]{border-left-color:#d9534f}
.pl-toast.show{opacity:1;transform:translate(-50%,0)}
.pl-fab{position:fixed;left:12px;bottom:12px;z-index:900}
@media (prefers-reduced-motion:reduce){.pl-toast{transition:none}}
`;
