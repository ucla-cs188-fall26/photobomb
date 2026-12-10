import { Sparkles, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

export default function AnalysisOptions({ selectedCount, previous, preferenceNote, pending, error, onClose, onAnalyze }) {
  const dialogRef = useRef(null)
  const [prompt, setPrompt] = useState(previous?.prompt ?? '')
  const [quantity, setQuantity] = useState(Math.min(previous?.shortlist_count ?? 15, selectedCount))

  useEffect(() => {
    const dialog = dialogRef.current
    dialog.showModal()
    return () => dialog.close()
  }, [])

  function submit(event) {
    event.preventDefault()
    if (!pending) onAnalyze({ prompt: prompt.trim(), shortlist_count: Number(quantity) })
  }

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="analysis-options-title"
      className="m-auto max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-[374px] overflow-y-auto rounded-[28px] border border-white/10 bg-[#1c1c1f] p-0 text-white shadow-[0_24px_70px_rgba(0,0,0,0.55)] backdrop:bg-black/55 backdrop:backdrop-blur-sm"
      onCancel={(event) => {
        event.preventDefault()
        if (!pending) onClose()
      }}
    >
      <form onSubmit={submit} className="p-5">
        <header className="mb-5 flex items-start justify-between gap-3">
          <div>
            <h2 id="analysis-options-title" className="m-0 text-[22px] font-semibold">Find your picks</h2>
            <p className="m-0 mt-1 text-[13px] text-white/60">{selectedCount} {selectedCount === 1 ? 'photo' : 'photos'} selected</p>
          </div>
          <button type="button" aria-label="Close analysis options" disabled={pending} onClick={onClose} className="grid size-9 shrink-0 place-items-center rounded-full bg-white/10 text-white/80 disabled:opacity-45">
            <X size={17} aria-hidden="true" />
          </button>
        </header>

        <fieldset disabled={pending} className="m-0 flex flex-col gap-4 border-0 p-0">
          <div>
            <label htmlFor="photo-prompt" className="mb-2 block text-[14px] font-medium">
              What are you looking for? <span className="text-white/55">(optional)</span>
            </label>
            <textarea
              id="photo-prompt"
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              maxLength={600}
              rows={3}
              aria-describedby="photo-prompt-help"
              placeholder="The best-looking photos for my travel Instagram post"
              className="w-full resize-y rounded-xl border border-white/15 bg-black/30 px-3 py-2 text-[16px] text-white placeholder:text-white/40 focus-visible:outline-2 focus-visible:outline-[#82b9ff]"
            />
            <p id="photo-prompt-help" className="m-0 mt-1 text-[12px] leading-5 text-white/60">
              Describe the subject, mood, occasion, or how you’ll use the photos.
              {preferenceNote && ' Your saved preferences also apply.'}
            </p>
          </div>
          <div className="flex items-center justify-between gap-3">
            <label htmlFor="shortlist-count" className="text-[14px] font-medium">Photos to add to shortlist</label>
            <input
              id="shortlist-count"
              type="number"
              inputMode="numeric"
              min={1}
              max={selectedCount}
              step={1}
              required
              aria-describedby="shortlist-count-help"
              value={quantity}
              onChange={(event) => setQuantity(event.target.value)}
              className="w-20 rounded-xl border border-white/15 bg-black/30 px-3 py-2 text-[16px] text-white focus-visible:outline-2 focus-visible:outline-[#82b9ff]"
            />
          </div>
          <p id="shortlist-count-help" className="m-0 text-[12px] text-white/60">Similar photos share one spot in the shortlist.</p>
        </fieldset>

        {error && <p role="alert" className="m-0 mt-4 text-[13px] text-red-300">{error}</p>}
        <button type="submit" disabled={pending} className="mt-5 flex w-full items-center justify-center gap-2 rounded-full bg-[#007aff] px-4 py-3 text-[14px] font-semibold text-white disabled:opacity-50">
          <Sparkles size={16} aria-hidden="true" /> {pending ? 'Analyzing photos…' : 'Analyze photos'}
        </button>
      </form>
    </dialog>
  )
}
