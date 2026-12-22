import { useState } from 'react'
import { ArrowLeft, MapPin, Phone, Radio, Sprout } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'
import type { FarmDevice } from '../../api/types'
import { api } from '../../api/client'
import { useAsync } from '../../lib/hooks'
import { Card, ErrorBox, Pill } from '../../ui/kit'
import { useToast } from '../../ui/Toast'
import { PanelBone, pct } from '../panels'

const LEVEL: Record<string, 'ember' | 'ochre' | 'neutral'> = { high: 'ember', medium: 'ochre', low: 'neutral' }

/** Most farmers ring the office rather than open the app. The answer belongs on
 *  the alert either way, which is also the only way the follow-up numbers stop
 *  reading zero. */
function RecordIt({ alertId, onDone }: { alertId: number; onDone: () => void }) {
  const [busy, setBusy] = useState(false)
  const { say, complain } = useToast()
  const record = async (outcome: 'found' | 'nothing_found') => {
    setBusy(true)
    try {
      await api.recordInspection(alertId, outcome)
      say(outcome === 'found' ? 'Recorded: they found it.' : 'Recorded: nothing found.')
      onDone()
    } catch (e) {
      complain((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <span className="flex items-center gap-1">
      <button onClick={() => record('found')} disabled={busy}
        className="rounded-full border border-ember/40 text-ember px-2 py-0.5 text-[12px] font-medium hover:bg-ember/5 disabled:opacity-50">
        found it
      </button>
      <button onClick={() => record('nothing_found')} disabled={busy}
        className="rounded-full border border-soil-dark/20 px-2 py-0.5 text-[12px] hover:bg-soil-dark/5 disabled:opacity-50">
        nothing
      </button>
    </span>
  )
}

/** One farm, everything the office knows about it — what an officer wants in
 *  front of them before they ring the farmer or send somebody out. */
export default function FarmPage() {
  const { id } = useParams()
  const d = useAsync(() => api.farmDossier(Number(id)), [id])

  if (d.error) return <Card className="p-4"><ErrorBox error={d.error} onRetry={d.reload} /></Card>
  if (!d.data) return <PanelBone rows={8} />
  const { farm } = d.data

  return (
    <>
      <Link to="/officer/queue" className="inline-flex items-center gap-1 text-sm text-soil-dark/70 hover:text-soil-dark">
        <ArrowLeft className="w-4 h-4" /> Queue
      </Link>

      <Card className="p-5 lg:p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="font-instrument-serif text-3xl leading-tight">{farm.farmer_name}</h1>
            <p className="text-sm text-soil-dark/70 flex items-center gap-1.5 mt-1">
              <MapPin className="w-3.5 h-3.5" />
              {[farm.village, farm.district].filter(Boolean).join(' · ')}
            </p>
            <p className="text-sm text-soil-dark/70 flex items-center gap-1.5 mt-1">
              <Sprout className="w-3.5 h-3.5" />
              {farm.crop_name}{farm.variety ? ` (${farm.variety})` : ''} · {farm.stage_name} · {farm.das} days · {farm.area_acres} acres
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {d.data.open_problems > 0 && <Pill tone="ember">{d.data.open_problems} open</Pill>}
            {d.data.inspection_rate != null && (
              <Pill tone="neutral">{pct(d.data.inspection_rate)} of alerts inspected</Pill>
            )}
            {d.data.found_rate != null && (
              <Pill tone="ochre">{pct(d.data.found_rate)} of those found something</Pill>
            )}
            <a href="tel:1800-180-1551" className="inline-flex items-center gap-1.5 rounded-full border border-soil-dark/20 px-3 py-1.5 text-[13px] font-medium">
              <Phone className="w-3.5 h-3.5" /> Kisan Call Centre
            </a>
          </div>
        </div>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="p-4">
          <h2 className="text-[13px] font-semibold  text-soil-dark/70">Alerts sent to this farm</h2>
          {d.data.alerts.length === 0 ? (
            <p className="mt-3 text-sm text-soil-dark/70">No alert has been raised for this field.</p>
          ) : (
            <ul className="mt-3 divide-y divide-soil-dark/10">
              {d.data.alerts.map((a) => (
                <li key={a.id} className="py-2.5 flex items-center justify-between gap-3">
                  <span className="min-w-0">
                    <span className="block text-sm font-medium truncate">{a.name}</span>
                    <span className="block text-[12px] text-soil-dark/70">{a.issued_on} · {a.trigger}</span>
                  </span>
                  <span className="flex items-center gap-1.5 shrink-0">
                    <Pill tone={LEVEL[a.level] ?? 'neutral'}>{a.level}</Pill>
                    {a.outcome
                      ? <Pill tone={a.outcome === 'found' ? 'ember' : 'leaf'}>
                          {a.outcome === 'found' ? 'found it' : a.outcome === 'nothing_found' ? 'nothing found' : a.outcome}
                        </Pill>
                      : <RecordIt alertId={a.id} onDone={d.reload} />}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card className="p-4">
          <h2 className="text-[13px] font-semibold  text-soil-dark/70">Cases and verdicts</h2>
          {d.data.cases.length === 0 && d.data.confirmations.length === 0 ? (
            <p className="mt-3 text-sm text-soil-dark/70">Nothing has been escalated from this field.</p>
          ) : (
            <>
              <ul className="mt-3 space-y-1.5">
                {d.data.cases.map((c) => (
                  <li key={c.id}>
                    <Link to={`/officer/queue?q=${encodeURIComponent(farm.farmer_name)}`}
                      className="flex items-center justify-between gap-3 rounded-xl px-2 py-1.5 hover:bg-cream">
                      <span className="text-sm">Case #{c.id} <span className="text-soil-dark/70">· {c.reason.replace(/_/g, ' ').toLowerCase()}</span></span>
                      <Pill tone={c.status === 'open' ? 'ochre' : 'leaf'}>{c.status}</Pill>
                    </Link>
                  </li>
                ))}
              </ul>
              {d.data.confirmations.length > 0 && (
                <ul className="mt-3 border-t border-soil-dark/10 pt-3 space-y-2">
                  {d.data.confirmations.map((c, i) => (
                    <li key={i} className="text-sm">
                      <span className="font-medium">{c.final_label.replace(/_/g, ' ')}</span>
                      <span className="text-soil-dark/70"> · {c.verdict} by {c.expert}{c.on ? ` · ${c.on}` : ''}</span>
                      {c.notes && <span className="block text-[13px] text-soil-dark/70">“{c.notes}”</span>}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </Card>
      </div>

      <Devices farmId={farm.id} />
    </>
  )
}

/** The traps and probes posting to this field, for the desk that usually hangs
 *  them. An officer installs the pheromone trap and flashes the counter; asking
 *  the farmer to read a key back over the telephone is how keys end up in a
 *  WhatsApp group. The key is shown once, here, and never served again. */
function Devices({ farmId }: { farmId: number }) {
  const d = useAsync(() => api.devices(farmId), [farmId])
  const [label, setLabel] = useState('')
  const [kind, setKind] = useState<FarmDevice['kind']>('sensor')
  const [busy, setBusy] = useState(false)
  const [fresh, setFresh] = useState<FarmDevice | null>(null)
  const [error, setError] = useState<Error | null>(null)

  const add = async () => {
    setBusy(true)
    setError(null)
    try {
      setFresh(await api.addDevice(farmId, label.trim(), kind))
      setLabel('')
      d.reload()
    } catch (e) {
      setError(e as Error)
    } finally {
      setBusy(false)
    }
  }

  const revoke = async (id: number) => {
    setError(null)
    try {
      await api.revokeDevice(farmId, id)
      if (fresh?.id === id) setFresh(null)
      d.reload()
    } catch (e) {
      setError(e as Error)  // a key believed revoked must really be revoked
    }
  }

  const rows = d.data ?? []
  return (
    <Card className="p-4">
      <h2 className="flex items-center gap-1.5 text-[13px] font-semibold text-soil-dark/70">
        <Radio className="h-3.5 w-3.5" aria-hidden /> Traps and sensors posting to this field
      </h2>
      {rows.length === 0 ? (
        <p className="mt-3 text-sm text-soil-dark/70">No device posts to this field yet.</p>
      ) : (
        <ul className="mt-3 divide-y divide-soil-dark/10">
          {rows.map((x) => (
            <li key={x.id} className="flex items-center justify-between gap-3 py-2.5">
              <span className="min-w-0">
                <span className={`block truncate text-sm font-medium ${x.revoked ? 'text-soil-dark/50 line-through' : ''}`}>{x.label}</span>
                <span className="block text-[12px] text-soil-dark/70">
                  {x.kind} · {x.token_prefix}… · {x.readings} readings
                  {x.last_seen_at ? ` · last ${new Date(x.last_seen_at + 'Z').toLocaleDateString()}` : ' · nothing yet'}
                </span>
              </span>
              {!x.revoked && x.quiet && x.last_seen_at && <Pill tone="ochre">gone quiet</Pill>}
              {x.revoked ? <Pill tone="neutral">revoked</Pill> : (
                <button onClick={() => void revoke(x.id)}
                  className="shrink-0 rounded-full px-3 py-1.5 text-[13px] font-medium text-ember hover:bg-ember/10">
                  Revoke
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {fresh?.token && (
        <div className="mt-3 rounded-xl bg-[#fdf5e6] p-3">
          <p className="text-[13px] font-medium text-[#7a4f12]">
            Flash this key into the device now — it is shown once and cannot be read back.
          </p>
          <code className="mt-1.5 block break-all font-mono text-[12px]">{fresh.token}</code>
        </div>
      )}
      <div className="mt-3 flex flex-wrap items-end gap-2 border-t border-soil-dark/10 pt-3">
        <label className="min-w-[180px] flex-1 text-[12px] font-semibold text-soil-dark/70">
          What and where
          <input value={label} onChange={(e) => setLabel(e.target.value)} maxLength={60}
            placeholder="Pheromone trap, north corner"
            className="mt-1 w-full min-h-[40px] rounded-xl bg-[#f8f6f0] px-3 text-[14px] font-normal ring-1 ring-soil-dark/10 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]" />
        </label>
        <label className="text-[12px] font-semibold text-soil-dark/70">
          Sends
          <select value={kind} onChange={(e) => setKind(e.target.value as FarmDevice['kind'])}
            className="mt-1 min-h-[40px] rounded-xl bg-[#f8f6f0] px-3 text-[14px] font-normal ring-1 ring-soil-dark/10 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4b8b3b]">
            <option value="sensor">Sensor readings</option>
            <option value="trap">Trap counts</option>
            <option value="both">Both</option>
          </select>
        </label>
        <button onClick={add} disabled={busy || label.trim() === ''}
          className="min-h-[40px] rounded-full bg-[#1d4a2c] px-4 text-[14px] font-semibold text-white hover:bg-[#245a35] disabled:opacity-50">
          Add a device
        </button>
      </div>
      {error && <div className="mt-2"><ErrorBox error={error} /></div>}
    </Card>
  )
}
