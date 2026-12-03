import { useEffect, useRef } from 'react'

export default function DeletePhotosDialog({ count, permanent, pending, error, onCancel, onConfirm }) {
  const dialogRef = useRef(null)
  const photos = count === 1 ? 'this photo' : `${count} photos`

  useEffect(() => {
    const dialog = dialogRef.current
    dialog.showModal()
    return () => dialog.close()
  }, [])

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="delete-photos-title"
      aria-describedby="delete-photos-description"
      className="m-auto w-[calc(100%-2rem)] max-w-[374px] rounded-[24px] border border-white/10 bg-[#1c1c1f] p-5 text-white shadow-2xl backdrop:bg-black/60 backdrop:backdrop-blur-sm"
      onCancel={(event) => {
        event.preventDefault()
        if (!pending) onCancel()
      }}
    >
      <h2 id="delete-photos-title" className="m-0 text-[20px] font-semibold">
        {permanent ? 'Delete this photo permanently?' : `Move ${photos} to Recently Deleted?`}
      </h2>
      <p id="delete-photos-description" className="mb-0 mt-2 text-[14px] leading-5 text-white/70">
        {permanent ? 'The stored copy will be permanently removed from Photo Bomb.' : 'You can restore photos from Recently Deleted.'}
      </p>
      {error && <p role="alert" className="m-0 mt-4 text-[13px] text-red-300">{error}</p>}
      <div className="mt-5 flex flex-wrap justify-end gap-2">
        <button type="button" onClick={onCancel} disabled={pending} className="rounded-full bg-white/10 px-4 py-2 text-[14px] font-semibold disabled:opacity-50">
          Cancel
        </button>
        <button type="button" onClick={onConfirm} disabled={pending} className="rounded-full bg-[#b8253b] px-4 py-2 text-[14px] font-semibold disabled:opacity-50">
          {pending ? 'Deleting…' : permanent ? 'Delete permanently' : 'Move to Recently Deleted'}
        </button>
      </div>
    </dialog>
  )
}
