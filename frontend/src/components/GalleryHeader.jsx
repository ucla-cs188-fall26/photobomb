import { LoaderCircle, Sparkles } from 'lucide-react'

export default function GalleryHeader({
  photosCount,
  analyzing,
  canReview,
  hasResults,
  reviewCount,
  selectedCount,
  selecting,
  disabled,
  onOptimizerClick,
  onSelectModeToggle,
}) {
  const reviewing = canReview && !selecting
  const resultsAvailable = hasResults && !selecting
  let label = 'AI Optimize'
  if (analyzing) label = 'Analyzing photos'
  else if (reviewing) label = reviewCount ? `Review ${reviewCount} ${reviewCount === 1 ? 'photo' : 'photos'}` : 'Finish review'
  else if (resultsAvailable) label = 'View picks'

  return (
    <header className="relative z-10 flex h-[76px] shrink-0 items-center justify-between border-b border-white/10 bg-[#171719] px-5 text-white">
      <div className="flex flex-col">
        <h1 className="m-0 text-[28px] font-bold leading-[30px] tracking-[-0.6px]">Library</h1>
        <span className="mt-0.5 text-[13px] font-medium">{photosCount} {photosCount === 1 ? 'Photo' : 'Photos'}</span>
      </div>
      <div className="flex items-center gap-2">
        <button
          className={`grid size-9 place-items-center rounded-full text-white transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${reviewing || resultsAvailable ? 'bg-green-600' : 'bg-[#007aff]'}`}
          type="button"
          aria-label={label}
          title={label}
          disabled={disabled || (selectedCount === 0 && !reviewing && !resultsAvailable)}
          onClick={onOptimizerClick}
        >
          {analyzing ? <LoaderCircle size={17} className="animate-spin" aria-hidden="true" /> : <Sparkles size={16} aria-hidden="true" />}
        </button>
        <button
          className="rounded-full bg-neutral-800 px-3 py-1.5 text-[12px] font-medium text-white disabled:opacity-45"
          type="button"
          aria-pressed={selecting}
          disabled={disabled || photosCount === 0}
          onClick={onSelectModeToggle}
        >
          {selecting ? 'Cancel' : 'Select'}
        </button>
      </div>
    </header>
  )
}
