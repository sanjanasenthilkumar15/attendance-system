import React, { useEffect, useState } from 'react';
import { X, ExternalLink } from 'lucide-react';
import { API_ORIGIN } from './ui';

// "Evidence" overlay: measured accuracy, real-incident case studies, data credits. Every number comes from a report
// file on the backend (/api/evidence, /api/case_studies); nothing here is typed in by hand except the wording.

const CLASSES = ['Industrial Fire', 'Gas Flare', 'Mining Thermal Activity', 'Agricultural Burn', 'Wildfire', 'Unclassified Thermal Anomaly'];
const SHORT = { 'Industrial Fire': 'Industrial fire', 'Gas Flare': 'Gas flare', 'Mining Thermal Activity': 'Mining thermal',
  'Agricultural Burn': 'Agricultural burn', Wildfire: 'Wildfire', 'Unclassified Thermal Anomaly': 'Unclassified' };
const SIGNAL = {
  strong:   { label: 'STRONG SIGNAL',   color: '#E5484D' },
  moderate: { label: 'CLEAR SIGNAL',    color: '#E8712D' },
  weak:     { label: 'WEAK / ROUTINE-LEVEL', color: '#98A2B3' },
  none:     { label: 'NOT VISIBLE FROM SPACE', color: '#6F7C89' },
};
const PRIORITY = { Immediate: '#E5484D', Urgent: '#E8712D', Verify: '#98A2B3', Monitor: '#4CC38A' };
const pct = (x, d = 0) => (x == null ? '—' : `${(x * 100).toFixed(d)}%`);

function useJson(path) {
  const [state, setState] = useState({ data: null, error: null });
  useEffect(() => {
    let live = true;
    fetch(`${API_ORIGIN}${path}`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((data) => { if (live) setState({ data, error: null }); })
      .catch((e) => { if (live) setState({ data: null, error: e.message }); });
    return () => { live = false; };
  }, [path]);
  return state;
}

function Metric({ big, unit, label, how, tone }) {
  return (
    <div className="border border-line bg-panel-2 rounded p-3.5 flex flex-col">
      <div className="flex items-baseline gap-1">
        <span className="tele text-[28px] font-semibold leading-none" style={{ color: tone || 'var(--color-ink)' }}>{big}</span>
        {unit && <span className="text-[12px] text-ink-2">{unit}</span>}
      </div>
      <div className="mt-1.5 text-[13px] font-medium text-ink leading-snug">{label}</div>
      <div className="mt-1.5 text-[11.5px] text-ink-2 leading-snug">{how}</div>
    </div>
  );
}

function Section({ title, children, note }) {
  return (
    <section className="mt-6">
      <h3 className="text-[14px] font-semibold text-ink">{title}</h3>
      {note && <p className="mt-1 text-[12px] text-ink-2 leading-snug max-w-[70ch]">{note}</p>}
      <div className="mt-3">{children}</div>
    </section>
  );
}

function RecallBars({ nu, old }) {
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-4 text-[11.5px] text-ink-2">
        <span className="flex items-center gap-1.5"><span className="w-3 h-2 rounded-sm" style={{ background: 'var(--color-amber)' }} />Real-data model</span>
        <span className="flex items-center gap-1.5"><span className="w-3 h-2 rounded-sm bg-ink-3" />Old synthetic model, same rows</span>
      </div>
      {CLASSES.map((c) => (
        <div key={c} className="grid grid-cols-[150px_1fr_84px] items-center gap-2 text-[12px]">
          <span className="text-ink">{SHORT[c]}</span>
          <div className="space-y-1">
            <div className="h-2 bg-line-2 rounded-sm"><div className="h-2 rounded-sm" style={{ width: pct(nu.recall[c]), background: 'var(--color-amber)' }} /></div>
            <div className="h-2 bg-line-2 rounded-sm"><div className="h-2 rounded-sm bg-ink-3" style={{ width: pct(old.recall[c]) }} /></div>
          </div>
          <span className="tele text-[11.5px] text-ink-2 text-right">{pct(nu.recall[c])} / {pct(old.recall[c])}</span>
        </div>
      ))}
    </div>
  );
}

function AccuracyTab() {
  const { data: e, error } = useJson('/api/evidence');
  if (error) return <div className="text-bad text-sm p-6">Could not load the evidence report ({error}).</div>;
  if (!e) return <div className="text-ink-3 text-sm p-6 tele">loading…</div>;
  const inc = e.incidents, fa = e.false_alarms, cm = e.class_model, pm = e.persistence_model, bl = e.baseline, nf = e.nightfire;
  const clear = inc ? inc.strong + inc.moderate : null;
  return (
    <div>
      <p className="text-[13px] text-ink-2 max-w-[75ch] leading-relaxed">
        Every figure comes from a test run on real data that the models did not train on, and each card says how it was measured.
        The section at the bottom lists what we do <em>not</em> claim.
      </p>

      <div className="mt-4 grid grid-cols-1 md:grid-cols-3 gap-3">
        {inc && (
          <Metric big={`${clear} / ${inc.visible_from_space}`} label="real incidents show a clear thermal signature at the site"
            how={`${inc.incidents} news-reported Indian industrial incidents replayed through FIRMS archives. Only detections within 5 km of the reported site count. ${inc.visible_from_space} left a thermal trace there: ${inc.strong} strong, ${inc.moderate} clear, ${inc.weak} routine-level heat only. ${inc.not_visible} left none we could match (brief, small, cold leaks or under cloud).`} tone="var(--color-amber)" />
        )}
        {fa && (
          <Metric big={`${fa.false_alarms} / ${fa.detections.toLocaleString()}`} label={`false alarms (${fa.false_alarm_rate_pct}%)`}
            how="Detections in Punjab / Haryana crop-burning belts and Similipal / Uttarakhand forests, where no industrial fire is expected. A false alarm = called an industrial fire or flare. Both were on a mapped facility." tone="var(--color-ok)" />
        )}
        {cm && (
          <Metric big={pct(cm.new.accuracy)} label="class accuracy on places never seen in training"
            how={`Random forest trained on ${cm.samples?.toLocaleString()} real detections, scored by 5-fold spatial cross-validation on 1° map tiles. The old synthetic-data model scored ${pct(cm.old_synthetic.accuracy)} on the same rows.`} />
        )}
        {pm && (
          <Metric big={pm.cv.auc.toFixed(3)} label="persistent-heat-source model, AUC"
            how={`Learns from NASA's own static-source flag on ${pm.data.rows.toLocaleString()} real 2024 MODIS detections, spatial cross-validated. Used as a gate, it lifts precision of "on a plant" from ${pct(pm.cv.baseline_rule_on_facility.precision, 1)} to ${pm.on_facility_gate.precision_pct}% while keeping ${pm.on_facility_gate.keeps_pct_of_static}% of true persistent sources.`} />
        )}
        {bl && (
          <Metric big={`${bl.persistent_source_type2.flagged_anomalous_pct}% vs ${bl.transient_type0.flagged_anomalous_pct}%`} label="abnormal-for-this-site flags: routine vs transient heat"
            how={`Per-plant baseline built from ${bl.baseline}, tested out-of-time on ${bl.test}: persistent sources are rarely flagged, transient fires at plants are flagged about ${Math.round(bl.transient_type0.flagged_anomalous_pct / bl.persistent_source_type2.flagged_anomalous_pct)}× as often.`} />
        )}
        {nf && nf.gas_flare && (
          <Metric big={`${nf.gas_flare.pct_hot_ge_1400k}%`} label={`of our "Gas flare" detections are ≥ 1,400 K`}
            how={`Independent check with VIIRS Nightfire source temperatures (${nf.matched?.toLocaleString()} matched detections). Only ${nf.agreement?.agri_or_wildfire_hot_pct}% of crop / forest fires are that hot. Real flares burn hotter than vegetation.`} />
        )}
      </div>

      {cm && (
        <Section title="Which classes does the model get right?" note="Recall = share of that class's true cases the model finds. Crop and forest recall is inflated because land cover is both label source and feature; Mining and Gas flare are the weak spots.">
          <RecallBars nu={cm.new} old={cm.old_synthetic} />
        </Section>
      )}

      {fa && (
        <Section title="False-alarm test, by region" note="Share of detections that came out as the class expected for that terrain.">
          <div className="border border-line rounded overflow-hidden">
            {fa.regions.map((r) => (
              <div key={r.region} className="grid grid-cols-[1fr_90px_110px] gap-2 px-3 py-2 text-[12px] border-b border-line-2 last:border-b-0">
                <span className="text-ink truncate">{r.region}</span>
                <span className="tele text-ink-2 text-right">{r.detections} det.</span>
                <span className="tele text-ink text-right">{r.expected_class_pct != null ? `${r.expected_class_pct}% as expected` : '—'}</span>
              </div>
            ))}
          </div>
        </Section>
      )}

      <Section title="INSAT-3DR (geostationary, every 30 minutes)" note={e.insat.method}>
        <div className="border border-line rounded overflow-hidden">
          {e.insat.runs.map((r) => (
            <div key={r.day} className="grid grid-cols-[110px_1fr_1fr_1fr] gap-2 px-3 py-2 text-[12px] border-b border-line-2 last:border-b-0">
              <span className="text-ink">{r.day}</span>
              <span className="tele text-ink-2">{r.modis_fires_ge_100mw} MODIS fires ≥ 100 MW</span>
              <span className="tele text-ink">recall {r.recall_ge_100mw_pct}%</span>
              <span className="tele text-ink-2">hit-rate {r.hit_rate_pct}%</span>
            </div>
          ))}
        </div>
        <p className="mt-2 text-[12px] text-ink-2">{e.insat.reading}</p>
      </Section>

      {e.feedback && (
        <Section title="Operator review" note="Every popup has Correct / False alarm / Wrong class buttons. Verdicts are stored, a false-alarm verdict silences that alert, and the labelled set can be exported for retraining.">
          <div className="flex items-center gap-6 text-[13px]">
            <span><span className="tele text-[20px] text-ink">{e.feedback.reviewed}</span> <span className="text-ink-2">reviewed</span></span>
            <span><span className="tele text-[20px] text-ink">{e.feedback.confirmed_pct == null ? '—' : `${e.feedback.confirmed_pct}%`}</span> <span className="text-ink-2">confirmed correct</span></span>
            <a href={`${API_ORIGIN}/api/feedback/export.csv`} className="text-amber text-[12px] hover:underline">Export labelled detections (CSV)</a>
          </div>
        </Section>
      )}

      <Section title="What we do not claim">
        <ul className="space-y-2 max-w-[80ch]">
          {e.limits.map((l) => (
            <li key={l} className="flex gap-2 text-[12.5px] text-ink-2 leading-snug"><span className="text-amber shrink-0">•</span>{l}</li>
          ))}
        </ul>
      </Section>
    </div>
  );
}

function FrpBars({ det }) {
  if (!det || det.length < 2) return null;
  const max = Math.max(...det.map((d) => d.frp), 1);
  return (
    <div className="flex items-end gap-[2px] h-9" role="img" aria-label="FRP of each detection in the window">
      {det.map((d, i) => (
        <div key={i} title={`${d.date} ${d.time}Z · ${d.frp} MW`} className="flex-1 min-w-[3px] rounded-t-sm"
          style={{ height: `${Math.max(6, (d.frp / max) * 100)}%`, background: 'var(--color-amber)', opacity: 0.85 }} />
      ))}
    </div>
  );
}

function CaseCard({ c }) {
  const sig = SIGNAL[c.signal] || SIGNAL.none;
  const t = c.top;
  const rec = c.recommendation;
  return (
    <article className="border border-line bg-panel-2 rounded overflow-hidden flex flex-col">
      <div className="grid grid-cols-[132px_1fr]">
        {c.image ? (
          <img src={`${API_ORIGIN}${c.image.path}`} alt={`${c.image.sensor} true-colour, ${c.image.date}`}
            className="w-[132px] h-full min-h-[132px] object-cover border-r border-line" loading="lazy"
            onError={(e) => { e.currentTarget.style.visibility = 'hidden'; }} />
        ) : (
          <div className="w-[132px] min-h-[132px] grid place-items-center text-[10.5px] text-ink-3 border-r border-line px-2 text-center">no satellite image for this date</div>
        )}
        <div className="p-3 min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="tele text-[9.5px] font-semibold px-1.5 py-0.5 rounded-sm border" style={{ color: sig.color, borderColor: sig.color }}>{sig.label}</span>
            <span className="tele text-[10px] text-ink-3">{c.date} · {c.kind}</span>
          </div>
          <h4 className="mt-1.5 text-[13px] font-semibold text-ink leading-snug">{c.name}</h4>
          <div className="mt-1 text-[12px] font-medium" style={{ color: sig.color === '#6F7C89' ? 'var(--color-ink-2)' : sig.color }}>{c.headline}</div>
        </div>
      </div>
      <div className="px-3 pb-3 pt-2 border-t border-line-2 text-[12px] text-ink-2 leading-snug space-y-2">
        {c.why && <p>{c.why}</p>}
        {t && (
          <dl className="grid grid-cols-4 gap-2">
            {[['Peak FRP', `${c.peak_frp} MW`], ['Class', SHORT[t.classification] || t.classification], ['Risk', `${t.risk_score} ${t.severity}`], ['Site', `${t.distance_km} km`]].map(([k, v]) => (
              <div key={k} className="min-w-0"><dt className="text-[9.5px] uppercase tracking-wide text-ink-3">{k}</dt><dd className="tele text-ink truncate" title={String(v)}>{v}</dd></div>
            ))}
          </dl>
        )}
        {t?.facility && <div className="text-[11.5px]">Nearest facility: <span className="text-ink">{t.facility}</span></div>}
        <FrpBars det={c.detections} />
        {rec && (
          <div className="pt-1">
            <span className="tele text-[9.5px] font-semibold px-1.5 py-0.5 rounded-sm border mr-1.5" style={{ color: PRIORITY[rec.priority], borderColor: PRIORITY[rec.priority] }}>{rec.priority.toUpperCase()}</span>
            <span className="text-ink">{rec.actions[0] ? `${rec.actions[0].who}: ${rec.actions[0].action}` : rec.headline}</span>
          </div>
        )}
        <a href={c.source_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-[11px] text-amber hover:underline">
          Incident report <ExternalLink className="w-3 h-3" />
        </a>
      </div>
    </article>
  );
}

function CasesTab() {
  const { data, error } = useJson('/api/case_studies');
  const [f, setF] = useState('all');
  if (error) return <div className="text-bad text-sm p-6">Could not load case studies ({error}).</div>;
  if (!data) return <div className="text-ink-3 text-sm p-6 tele">loading…</div>;
  const s = data.summary;
  const count = (k) => data.cases.filter((c) => c.signal === k).length;
  const tabs = [['all', `All ${data.cases.length}`], ['strong', `Strong ${count('strong')}`], ['moderate', `Clear ${count('moderate')}`], ['weak', `Weak ${count('weak')}`], ['none', `Not visible ${count('none')}`]];
  const list = f === 'all' ? data.cases : data.cases.filter((c) => c.signal === f);
  const order = { strong: 0, moderate: 1, weak: 2, none: 3 };
  return (
    <div>
      <p className="text-[13px] text-ink-2 max-w-[80ch] leading-relaxed">
        {s.incidents} real, news-reported Indian industrial incidents replayed through the current system using NASA's FIRMS archive for the date.
        {' '}Each is graded by how strong the thermal signature was, because a plant showing <em>some</em> heat on the day is not the same as detecting the incident.
        Images are same-day NASA true-colour (250–375 m): they show smoke or burn scars from big fires, not the fire itself.
      </p>
      <div className="mt-3 flex flex-wrap gap-1.5">
        {tabs.map(([k, label]) => (
          <button key={k} onClick={() => setF(k)} aria-pressed={f === k}
            className={`h-8 px-3 rounded border text-[12px] ${f === k ? 'border-amber bg-raise text-ink font-semibold' : 'border-line text-ink-2 hover:bg-raise'}`}>{label}</button>
        ))}
      </div>
      <div className="mt-4 grid grid-cols-1 xl:grid-cols-2 gap-3">
        {[...list].sort((a, b) => order[a.signal] - order[b.signal] || (b.peak_frp || 0) - (a.peak_frp || 0)).map((c) => <CaseCard key={c.name + c.date} c={c} />)}
      </div>
    </div>
  );
}

function CreditsTab() {
  const { data: e, error } = useJson('/api/evidence');
  if (error) return <div className="text-bad text-sm p-6">Could not load ({error}).</div>;
  if (!e) return <div className="text-ink-3 text-sm p-6 tele">loading…</div>;
  return (
    <div>
      <p className="text-[13px] text-ink-2 max-w-[75ch] leading-relaxed">Everything is built on open or publicly accessible data. Thank you to the teams that publish it.</p>
      <div className="mt-4 border border-line rounded overflow-hidden">
        {e.sources.map((s) => (
          <div key={s.name} className="grid grid-cols-1 md:grid-cols-[250px_1fr_260px] gap-x-4 gap-y-0.5 px-3 py-2.5 border-b border-line-2 last:border-b-0 text-[12.5px]">
            <span className="text-ink font-medium">{s.name}</span>
            <span className="text-ink-2">{s.use}</span>
            <span className="text-ink-3">{s.by}</span>
          </div>
        ))}
      </div>
      {e.live && (
        <Section title="What is in this database right now">
          <div className="border border-line rounded overflow-hidden">
            {e.live.map((r) => (
              <div key={r.source} className="grid grid-cols-[100px_120px_1fr] gap-2 px-3 py-2 text-[12px] border-b border-line-2 last:border-b-0">
                <span className="text-ink">{r.source === 'demo' ? 'Demo (replayed)' : 'Live'}</span>
                <span className="tele text-ink-2">{r.detections} detections</span>
                <span className="tele text-ink-3">{r.from} → {r.to}</span>
              </div>
            ))}
          </div>
        </Section>
      )}
    </div>
  );
}

export default function EvidencePanel({ onClose }) {
  const [tab, setTab] = useState('accuracy');
  useEffect(() => {
    const onKey = (ev) => { if (ev.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  const T = ({ id, children }) => (
    <button onClick={() => setTab(id)} aria-pressed={tab === id}
      className={`h-9 px-4 text-[13px] border-b-2 ${tab === id ? 'border-amber text-ink font-semibold' : 'border-transparent text-ink-2 hover:text-ink'}`}>{children}</button>
  );
  return (
    <div className="fixed inset-0 z-[3000] bg-black/60 grid place-items-center p-4" onClick={onClose} role="dialog" aria-modal="true" aria-label="Evidence">
      <div className="w-full max-w-[1100px] h-[90vh] bg-panel border border-line rounded flex flex-col" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between pl-5 pr-3 pt-3 border-b border-line">
          <div>
            <h2 className="text-[16px] font-semibold text-ink">Evidence: how accurate are we?</h2>
            <div className="flex mt-2 -mb-px">
              <T id="accuracy">Accuracy</T><T id="cases">Real incidents</T><T id="credits">Data &amp; credits</T>
            </div>
          </div>
          <button onClick={onClose} className="self-start w-8 h-8 grid place-items-center text-ink-2 hover:text-ink rounded hover:bg-raise" aria-label="Close"><X className="w-4 h-4" /></button>
        </div>
        <div className="flex-1 overflow-y-auto custom-scrollbar px-5 py-4">
          {tab === 'accuracy' ? <AccuracyTab /> : tab === 'cases' ? <CasesTab /> : <CreditsTab />}
        </div>
      </div>
    </div>
  );
}
