import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  FileText,
  GitCompare,
  RefreshCw,
  Search,
  Trash2,
  Upload,
  X,
} from 'lucide-react';

const API = '/api';

function StatusBadge({ status, progress }) {
  if (status === 'completed') {
    return <span className="badge badge-ok"><CheckCircle2 size={12} /> Completed</span>;
  }
  if (status === 'failed') {
    return <span className="badge badge-err"><AlertTriangle size={12} /> Failed</span>;
  }
  return (
    <span>
      <span className="badge badge-info">{status}</span>
      <span className="progress-bar">
        <span className="progress-fill" style={{ width: `${progress || 10}%` }} />
      </span>
    </span>
  );
}

export default function App() {
  const [tab, setTab] = useState('documents');
  const [docs, setDocs] = useState([]);
  const [metrics, setMetrics] = useState(null);
  const [crossVerify, setCrossVerify] = useState({ total_pairs: 0, matched: 0, mismatched: 0, results: [] });

  const [query, setQuery] = useState('');
  const [searchMode, setSearchMode] = useState('keyword');
  const [statusFilter, setStatusFilter] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [reviewOnly, setReviewOnly] = useState(false);

  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [notice, setNotice] = useState(null);

  const [selectedDoc, setSelectedDoc] = useState(null);
  const [editForm, setEditForm] = useState({});
  const [saving, setSaving] = useState(false);

  const fileInputRef = useRef(null);

  const fetchMetrics = useCallback(async () => {
    try {
      const res = await fetch(`${API}/metrics`);
      if (res.ok) setMetrics(await res.json());
    } catch {
      /* backend offline */
    }
  }, []);

  const fetchDocs = useCallback(async () => {
    try {
      const params = new URLSearchParams();
      if (query.trim()) {
        params.set('q', query.trim());
        params.set('mode', searchMode);
      }
      if (statusFilter) params.set('status', statusFilter);
      if (typeFilter) params.set('file_type', typeFilter);
      if (reviewOnly) params.set('needs_review', 'true');
      const res = await fetch(`${API}/documents?${params.toString()}`);
      if (res.ok) {
        const data = await res.json();
        setDocs(data.items || []);
      }
    } catch {
      /* backend offline */
    }
  }, [query, searchMode, statusFilter, typeFilter, reviewOnly]);

  const fetchCrossVerify = useCallback(async () => {
    try {
      const res = await fetch(`${API}/cross-verify`);
      if (res.ok) setCrossVerify(await res.json());
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    fetchDocs();
    fetchMetrics();
    fetchCrossVerify();
  }, [fetchDocs, fetchMetrics, fetchCrossVerify]);

  // Poll automatically while any document is queued or processing
  useEffect(() => {
    const hasActive = docs.some((d) => d.status === 'queued' || d.status === 'processing');
    if (!hasActive) return undefined;
    const id = setInterval(() => {
      fetchDocs();
      fetchMetrics();
    }, 1500);
    return () => clearInterval(id);
  }, [docs, fetchDocs, fetchMetrics]);

  const handleUpload = async (fileList) => {
    if (!fileList || fileList.length === 0) return;
    setUploading(true);
    setNotice(null);
    const fd = new FormData();
    Array.from(fileList).forEach((f) => fd.append('files', f));
    try {
      const res = await fetch(`${API}/documents/upload`, { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Upload failed');
      const rejMsg = data.rejected?.length ? ` (${data.rejected.length} rejected)` : '';
      setNotice({ type: 'ok', text: `Queued ${data.documents.length} file(s) for background processing${rejMsg}.` });
      fetchDocs();
      fetchMetrics();
    } catch (err) {
      setNotice({ type: 'err', text: err.message });
    } finally {
      setUploading(false);
    }
  };

  const openDocument = async (id) => {
    const res = await fetch(`${API}/documents/${id}`);
    if (!res.ok) return;
    const data = await res.json();
    setSelectedDoc(data);
    const ext = data.extracted || {};
    setEditForm({
      invoice_number: ext.invoice_number ?? '',
      invoice_date: ext.invoice_date ?? '',
      supplier_name: ext.supplier_name ?? '',
      customer_name: ext.customer_name ?? '',
      subtotal: ext.subtotal ?? '',
      tax: ext.tax ?? '',
      total: ext.total ?? '',
      currency: ext.currency ?? '',
      comment: '',
    });
  };

  const saveCorrection = async (e) => {
    e.preventDefault();
    if (!selectedDoc) return;
    setSaving(true);
    try {
      const payload = {
        invoice_number: editForm.invoice_number || null,
        invoice_date: editForm.invoice_date || null,
        supplier_name: editForm.supplier_name || null,
        customer_name: editForm.customer_name || null,
        subtotal: editForm.subtotal === '' ? null : Number(editForm.subtotal),
        tax: editForm.tax === '' ? null : Number(editForm.tax),
        total: editForm.total === '' ? null : Number(editForm.total),
        currency: editForm.currency || null,
        comment: editForm.comment || 'Manual reviewer correction',
      };
      const res = await fetch(`${API}/documents/${selectedDoc.id}/extract`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (res.ok) {
        const updated = await res.json();
        setSelectedDoc(updated);
        fetchDocs();
        fetchMetrics();
        setNotice({ type: 'ok', text: 'Manual correction saved and validation re-run.' });
      }
    } finally {
      setSaving(false);
    }
  };

  const reprocessDoc = async (id) => {
    await fetch(`${API}/documents/${id}/reprocess`, { method: 'POST' });
    fetchDocs();
    fetchMetrics();
  };

  const deleteDoc = async (id) => {
    await fetch(`${API}/documents/${id}`, { method: 'DELETE' });
    if (selectedDoc?.id === id) setSelectedDoc(null);
    fetchDocs();
    fetchMetrics();
  };

  const runCrossVerifyNow = async () => {
    const res = await fetch(`${API}/cross-verify`, { method: 'POST' });
    if (res.ok) setCrossVerify(await res.json());
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <h1>
            <svg width="26" height="26" viewBox="0 0 28 28" fill="none" aria-hidden="true">
              <rect x="7" y="2" width="17" height="20" rx="2.5" fill="#1a2340" stroke="#4f8cff" strokeOpacity="0.45" strokeWidth="1.6" />
              <rect x="4" y="4.5" width="17" height="20" rx="2.5" fill="#131a2e" stroke="#4f8cff" strokeOpacity="0.72" strokeWidth="1.6" />
              <rect x="1.5" y="7" width="17" height="19.5" rx="2.5" fill="#0b1020" stroke="#4f8cff" strokeWidth="1.8" />
              <line x1="5" y1="12" x2="15" y2="12" stroke="#4f8cff" strokeWidth="1.6" strokeLinecap="round" />
              <line x1="5" y1="16" x2="15" y2="16" stroke="#7dd3fc" strokeWidth="1.5" strokeLinecap="round" />
              <line x1="5" y1="20" x2="11.5" y2="20" stroke="#7dd3fc" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
            PaperMind
          </h1>
          <p>AI-Powered Financial Document Processing, Validation &amp; Cross-Verification</p>
        </div>
        <div className="tabs">
          <button className={`tab-btn ${tab === 'documents' ? 'active' : ''}`} onClick={() => setTab('documents')}>
            <FileText size={15} /> Documents
          </button>
          <button className={`tab-btn ${tab === 'crossverify' ? 'active' : ''}`} onClick={() => { setTab('crossverify'); fetchCrossVerify(); }}>
            <GitCompare size={15} /> Cross-Verify ({crossVerify.mismatched || 0})
          </button>
          <button className={`tab-btn ${tab === 'metrics' ? 'active' : ''}`} onClick={() => { setTab('metrics'); fetchMetrics(); }}>
            <BarChart3 size={15} /> Metrics
          </button>
        </div>
      </header>

      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">Total Documents</div>
          <div className="kpi-value">{metrics?.total_documents ?? 0}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Success Rate</div>
          <div className="kpi-value" style={{ color: '#86efac' }}>{metrics?.success_rate_pct ?? 0}%</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Needs Review</div>
          <div className="kpi-value" style={{ color: '#fcd34d' }}>{metrics?.needs_manual_review_count ?? 0}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Avg Processing</div>
          <div className="kpi-value">{metrics?.avg_processing_time_ms ?? 0} ms</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Cross-Verify Mismatches</div>
          <div className="kpi-value" style={{ color: '#fca5a5' }}>{crossVerify.mismatched ?? 0}</div>
        </div>
      </div>

      {tab === 'documents' && (
        <>
          <div className="card">
            <div
              className={`dropzone ${dragging ? 'dragging' : ''}`}
              onClick={() => fileInputRef.current?.click()}
              onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
              onDragLeave={() => setDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragging(false);
                handleUpload(e.dataTransfer.files);
              }}
            >
              <Upload size={26} color="#4f8cff" />
              <div><strong>{uploading ? 'Uploading...' : 'Drop multiple files here or click to browse'}</strong></div>
              <p>Supports PDF (digital &amp; scanned), JPG, PNG, TIFF, XLSX, XLS, and CSV</p>
              <input
                ref={fileInputRef}
                type="file"
                multiple
                hidden
                accept=".pdf,.jpg,.jpeg,.png,.tiff,.tif,.xlsx,.xls,.csv"
                onChange={(e) => handleUpload(e.target.files)}
              />
            </div>
            {notice && (
              <div className={`toast ${notice.type === 'err' ? 'toast-err' : ''}`}>{notice.text}</div>
            )}
          </div>

          <div className="card">
            <div className="toolbar">
              <div style={{ position: 'relative', flex: 1, minWidth: 220, display: 'flex', gap: 8 }}>
                <input
                  className="input search-input"
                  placeholder={searchMode === 'semantic' ? 'Semantic search (e.g. "cloud hosting invoice")...' : 'Keyword search (invoice #, supplier, text)...'}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </div>
              <select className="select" value={searchMode} onChange={(e) => setSearchMode(e.target.value)}>
                <option value="keyword">Keyword</option>
                <option value="semantic">Semantic (Vector)</option>
              </select>
              <select className="select" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
                <option value="">All Statuses</option>
                <option value="completed">Completed</option>
                <option value="processing">Processing</option>
                <option value="queued">Queued</option>
                <option value="failed">Failed</option>
              </select>
              <select className="select" value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)}>
                <option value="">All Types</option>
                <option value="pdf">PDF</option>
                <option value="image">Image</option>
                <option value="spreadsheet">Spreadsheet</option>
              </select>
              <label style={{ fontSize: '0.84rem', color: 'var(--muted)', display: 'flex', alignItems: 'center', gap: 6 }}>
                <input type="checkbox" checked={reviewOnly} onChange={(e) => setReviewOnly(e.target.checked)} />
                Needs review
              </label>
              <button className="btn btn-secondary" onClick={() => { fetchDocs(); fetchMetrics(); }}>
                <RefreshCw size={14} /> Refresh
              </button>
            </div>

            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Document</th>
                    <th>Type</th>
                    <th>Status</th>
                    <th>Invoice #</th>
                    <th>Supplier</th>
                    <th>Total</th>
                    <th>Validation</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {docs.length === 0 ? (
                    <tr>
                      <td colSpan={8} className="empty-state">
                        No documents found. Upload PDFs, images, Excel, or CSV files to begin.
                      </td>
                    </tr>
                  ) : (
                    docs.map((d) => (
                      <tr key={d.id}>
                        <td>
                          <strong>{d.filename}</strong>
                          {d.similarity_score != null && (
                            <div style={{ fontSize: '0.72rem', color: '#7dd3fc' }}>
                              Match score: {(d.similarity_score * 100).toFixed(1)}%
                            </div>
                          )}
                          {d.is_manually_corrected && (
                            <span className="badge badge-info" style={{ marginLeft: 6 }}>Corrected</span>
                          )}
                        </td>
                        <td><span className="badge badge-muted">{d.file_type}</span></td>
                        <td><StatusBadge status={d.status} progress={d.progress} /></td>
                        <td>{d.invoice_number || <span style={{ color: 'var(--muted)' }}>—</span>}</td>
                        <td>{d.supplier_name || <span style={{ color: 'var(--muted)' }}>—</span>}</td>
                        <td>{d.total != null ? `${d.currency || ''} ${Number(d.total).toFixed(2)}` : '—'}</td>
                        <td>
                          {d.status === 'failed' ? (
                            <span className="badge badge-err">Parse Error</span>
                          ) : d.needs_manual_review ? (
                            <span className="badge badge-warn">
                              <AlertTriangle size={12} /> Review ({d.error_count}E/{d.warning_count}W)
                            </span>
                          ) : d.status === 'completed' ? (
                            <span className="badge badge-ok">Valid</span>
                          ) : '—'}
                        </td>
                        <td>
                          <div style={{ display: 'flex', gap: 6 }}>
                            <button className="btn btn-secondary" onClick={() => openDocument(d.id)}>
                              <Search size={13} /> Inspect
                            </button>
                            {d.status === 'failed' && (
                              <button className="btn" onClick={() => reprocessDoc(d.id)}>
                                <RefreshCw size={13} /> Retry
                              </button>
                            )}
                            <button className="btn btn-danger" onClick={() => deleteDoc(d.id)} title="Delete">
                              <Trash2 size={13} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}

      {tab === 'crossverify' && (
        <div className="card">
          <div className="toolbar" style={{ justifyContent: 'space-between' }}>
            <div>
              <strong>PDF ↔ PDF &amp; PDF ↔ Excel Reconciliation</strong>
              <div style={{ fontSize: '0.84rem', color: 'var(--muted)' }}>
                Matches records by invoice number and flags discrepancies in subtotal, tax, total, or date.
              </div>
            </div>
            <button className="btn" onClick={runCrossVerifyNow}>
              <GitCompare size={14} /> Run Cross-Verification
            </button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Invoice #</th>
                  <th>Pair Type</th>
                  <th>Source Document</th>
                  <th>Target Document</th>
                  <th>Status</th>
                  <th>Discrepancies</th>
                </tr>
              </thead>
              <tbody>
                {crossVerify.results.length === 0 ? (
                  <tr><td colSpan={6} className="empty-state">No overlapping invoice numbers found yet. Upload matching PDF &amp; Excel/PDF files and run reconciliation.</td></tr>
                ) : (
                  crossVerify.results.map((r, idx) => (
                    <tr key={idx}>
                      <td><strong>{r.invoice_number}</strong></td>
                      <td><span className="badge badge-muted">{r.pair_type}</span></td>
                      <td>{r.source_filename}</td>
                      <td>{r.target_filename}</td>
                      <td>
                        {r.match_status === 'matched'
                          ? <span className="badge badge-ok">Matched</span>
                          : <span className="badge badge-err">Mismatch</span>}
                      </td>
                      <td>{r.discrepancies?.length ? r.discrepancies.join('; ') : 'All fields agree'}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'metrics' && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Live Processing Metrics</h3>
          <div className="form-grid">
            <div className="kpi-card">
              <div className="kpi-label">Failure Rate</div>
              <div className="kpi-value">{metrics?.failure_rate_pct ?? 0}%</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">OCR Documents Processed</div>
              <div className="kpi-value">{metrics?.ocr_documents_count ?? 0}</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Manually Corrected</div>
              <div className="kpi-value">{metrics?.manually_corrected_count ?? 0}</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Documents by Type</div>
              <div style={{ marginTop: 8, fontSize: '0.9rem', color: 'var(--muted)' }}>
                {metrics?.by_type && Object.entries(metrics.by_type).map(([k, v]) => (
                  <div key={k}>{k}: <strong style={{ color: 'var(--text)' }}>{v}</strong></div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      {selectedDoc && (
        <div className="modal-backdrop" onClick={() => setSelectedDoc(null)}>
          <div className="drawer" onClick={(e) => e.stopPropagation()}>
            <div className="drawer-header">
              <div>
                <h2 style={{ margin: 0, fontSize: '1.15rem' }}>{selectedDoc.filename}</h2>
                <div style={{ marginTop: 6, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                  <StatusBadge status={selectedDoc.status} progress={selectedDoc.progress} />
                  <span className="badge badge-muted">{selectedDoc.file_type}</span>
                  <span className="badge badge-muted">{selectedDoc.page_count} page(s)/sheet(s)</span>
                  {selectedDoc.ocr_used && <span className="badge badge-info">OCR Used</span>}
                  {selectedDoc.processing_time_ms != null && (
                    <span className="badge badge-muted">{selectedDoc.processing_time_ms} ms</span>
                  )}
                </div>
              </div>
              <button className="btn btn-secondary" onClick={() => setSelectedDoc(null)}><X size={16} /></button>
            </div>

            {selectedDoc.error_message && (
              <div className="issue-item issue-error">
                <strong>Processing Error:</strong> {selectedDoc.error_message}
              </div>
            )}

            <div className="section-title">Validation Issues ({selectedDoc.validation_issues?.length || 0})</div>
            {selectedDoc.validation_issues?.length ? (
              selectedDoc.validation_issues.map((i) => (
                <div key={i.id} className={`issue-item ${i.severity === 'error' ? 'issue-error' : 'issue-warning'}`}>
                  <strong>{i.severity.toUpperCase()} — {i.rule}:</strong> {i.message}
                </div>
              ))
            ) : (
              <div style={{ color: '#86efac', fontSize: '0.86rem' }}>No validation issues detected.</div>
            )}

            <div className="section-title">Extracted Information &amp; Manual Correction</div>
            <form onSubmit={saveCorrection}>
              <div className="form-grid">
                {[
                  ['invoice_number', 'Invoice Number', 'text'],
                  ['invoice_date', 'Invoice Date (YYYY-MM-DD)', 'text'],
                  ['supplier_name', 'Supplier Name', 'text'],
                  ['customer_name', 'Customer Name', 'text'],
                  ['subtotal', 'Subtotal', 'number'],
                  ['tax', 'Tax', 'number'],
                  ['total', 'Total', 'number'],
                  ['currency', 'Currency (ISO)', 'text'],
                ].map(([key, label, type]) => {
                  const conf = selectedDoc.extracted?.field_confidence?.[key];
                  return (
                    <div className="form-field" key={key}>
                      <label>
                        <span>{label}</span>
                        {conf != null && <span>{(conf * 100).toFixed(0)}% conf</span>}
                      </label>
                      <input
                        className="input"
                        type={type}
                        step={type === 'number' ? '0.01' : undefined}
                        value={editForm[key] ?? ''}
                        onChange={(e) => setEditForm({ ...editForm, [key]: e.target.value })}
                      />
                    </div>
                  );
                })}
              </div>
              <div className="form-field" style={{ marginTop: 12 }}>
                <label><span>Correction Note</span></label>
                <input
                  className="input"
                  placeholder="Reason for manual edit..."
                  value={editForm.comment ?? ''}
                  onChange={(e) => setEditForm({ ...editForm, comment: e.target.value })}
                />
              </div>
              <div style={{ marginTop: 12, display: 'flex', gap: 8 }}>
                <button className="btn" type="submit" disabled={saving}>
                  {saving ? 'Saving...' : 'Save Correction & Re-Validate'}
                </button>
                <button className="btn btn-secondary" type="button" onClick={() => reprocessDoc(selectedDoc.id)}>
                  <RefreshCw size={14} /> Reprocess File
                </button>
              </div>
            </form>

            {selectedDoc.extracted?.line_items?.length > 0 && (
              <>
                <div className="section-title">Line Items ({selectedDoc.extracted.line_items.length})</div>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr><th>Description</th><th>Qty</th><th>Unit Price</th><th>Amount</th></tr>
                    </thead>
                    <tbody>
                      {selectedDoc.extracted.line_items.map((li, i) => (
                        <tr key={i}>
                          <td>{li.description || '—'}</td>
                          <td>{li.quantity ?? '—'}</td>
                          <td>{li.unit_price ?? '—'}</td>
                          <td>{li.amount ?? '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}

            <div className="section-title">Extracted Raw Text</div>
            <pre className="raw-text">{selectedDoc.raw_text || 'No text extracted.'}</pre>

            <div className="section-title">Processing History</div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Time</th><th>Event</th><th>Status</th><th>Actor</th><th>Details</th></tr>
                </thead>
                <tbody>
                  {(selectedDoc.processing_history || []).map((h) => (
                    <tr key={h.id}>
                      <td style={{ whiteSpace: 'nowrap', fontSize: '0.76rem' }}>{h.created_at.slice(11, 19)}Z</td>
                      <td>{h.event}</td>
                      <td>{h.status}</td>
                      <td>{h.actor}</td>
                      <td>{h.details || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
