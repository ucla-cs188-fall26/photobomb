import { X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

export default function PhotoPreferences({ initialNote, pending, error, onClose, onSave, onEditQuiz }) {
  const dialogRef = useRef(null)
  const [note, setNote] = useState(initialNote)

  useEffect(() => {
    const dialog = dialogRef.current
    dialog.showModal()
    return () => dialog.close()
  }, [])

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="photo-preferences-title"
      className="m-auto max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-[374px] overflow-y-auto rounded-[28px] border border-white/10 bg-[#1c1c1f] p-0 text-white shadow-[0_24px_70px_rgba(0,0,0,0.55)] backdrop:bg-black/55 backdrop:backdrop-blur-sm"
      onCancel={(event) => {
        event.preventDefault()
        if (!pending) onClose()
      }}
    >
      <form className="p-5" onSubmit={(event) => { event.preventDefault(); if (!pending) onSave(note.trim()) }}>
        <header className="mb-5 flex items-center justify-between gap-3">
          <h2 id="photo-preferences-title" className="m-0 text-[22px] font-semibold">Your preferences</h2>
          <button type="button" aria-label="Close preferences" disabled={pending} onClick={onClose} className="grid size-9 shrink-0 place-items-center rounded-full bg-white/10 text-white/80 disabled:opacity-45">
            <X size={17} aria-hidden="true" />
          </button>
        </header>
        <label htmlFor="preference-note" className="mb-2 block text-[14px] font-medium">What do you usually like in photos?</label>
        <textarea
          id="preference-note"
          rows={4}
          maxLength={600}
          disabled={pending}
          value={note}
          onChange={(event) => setNote(event.target.value)}
          aria-describedby="preference-note-help"
          placeholder="I like candid moments, quiet landscapes, and warm evening light."
          className="w-full resize-y rounded-xl border border-white/15 bg-black/30 px-3 py-2 text-[16px] text-white placeholder:text-white/40 focus-visible:outline-2 focus-visible:outline-[#82b9ff]"
        />
        <p id="preference-note-help" className="m-0 mt-1 text-[12px] leading-5 text-white/60">Your note and quiz choices both help rank future shortlists.</p>
        {error && <p role="alert" className="m-0 mt-4 text-[13px] text-red-300">{error}</p>}
        <button type="submit" disabled={pending} className="mt-5 w-full rounded-full bg-[#007aff] px-4 py-3 text-[14px] font-semibold text-white disabled:opacity-50">
          {pending ? 'Saving…' : 'Save preferences'}
        </button>
        <button type="button" disabled={pending} onClick={onEditQuiz} className="mt-2 w-full rounded-full bg-white/10 px-4 py-3 text-[14px] font-semibold text-white disabled:opacity-50">Edit quiz choices</button>
      </form>
    </dialog>
  )
}
