import { FileSearch } from 'lucide-react'

export default function AnalysisIdle() {
  return (
    <div className="panel mx-auto mt-10 max-w-xl p-8 text-center">
      <FileSearch className="mx-auto text-volt-400" size={36} />
      <h2 className="mt-3 text-lg font-semibold">Modalità ANALYSIS attiva</h2>
      <p className="mt-2 text-[13px] text-ink-300">
        L’acquisizione real-time è sospesa. Caricare un dataset CSI/RSSI registrato nella sezione
        <a href="#/analysis" data-tip="Apre la pagina per caricare ed elaborare un file registrato." className="mx-1 text-volt-400 underline">Analisi offline</a>
        oppure tornare in DEMO o LIVE dal selettore in alto.
      </p>
    </div>
  )
}
