export default function SelectionFooter({ selectedCount, disabled, onSelectAll, onDelete }) {
  return (
    <footer className="flex h-[52px] shrink-0 items-center justify-between bg-neutral-700 px-4 text-[13px] font-bold text-white">
      <span aria-live="polite">
        {selectedCount === 0
          ? 'Select Items'
          : `${selectedCount} ${selectedCount === 1 ? 'Item' : 'Items'} Selected`}
      </span>
      <div className="flex items-center gap-2">
        <button className="rounded-full bg-white/10 px-3 py-2 disabled:opacity-45" type="button" disabled={disabled} onClick={onSelectAll}>
          Select all
        </button>
        <button className="rounded-full bg-black/25 px-3 py-2 text-red-200 disabled:opacity-45" type="button" disabled={disabled || selectedCount === 0} onClick={onDelete}>
          Delete
        </button>
      </div>
    </footer>
  )
}
