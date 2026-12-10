import { ArrowLeft, ImagePlus } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { getSession, sessionApi } from '../lib/api.js'
import AnalysisOptions from './AnalysisOptions.jsx'
import DeletePhotosDialog from './DeletePhotosDialog.jsx'
import GalleryHeader from './GalleryHeader.jsx'
import PhotoGrid from './PhotoGrid.jsx'
import PhotoPreferences from './PhotoPreferences.jsx'
import PreferenceQuiz from './PreferenceQuiz.jsx'
import SelectionFooter from './SelectionFooter.jsx'
import SwipeReview from './SwipeReview.jsx'

const MAX_PHOTOS = 100
const toolbarButton = 'rounded-full bg-white/10 px-3 py-2 text-[13px] font-semibold text-white enabled:hover:bg-white/20 disabled:opacity-45'

export default function Gallery({ quizPhotos }) {
  const [sessionId, setSessionId] = useState(null)
  const [photos, setPhotos] = useState([])
  const [quizOpen, setQuizOpen] = useState(false)
  const [analysisOpen, setAnalysisOpen] = useState(false)
  const [preferencesOpen, setPreferencesOpen] = useState(false)
  const [deleteRequest, setDeleteRequest] = useState(null)
  const [preferenceNote, setPreferenceNote] = useState('')
  const [selecting, setSelecting] = useState(false)
  const [selectedIds, setSelectedIds] = useState(() => new Set())
  const [run, setRun] = useState(null)
  const [view, setView] = useState('library')
  const [pending, setPending] = useState('Connecting to photo server…')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [connectionAttempt, setConnectionAttempt] = useState(0)
  const photoInput = useRef(null)
  const photoById = new Map(photos.map((photo) => [photo.id, photo]))
  const library = photos.filter((photo) => !photo.trashed_at)
  const trash = photos.filter((photo) => photo.trashed_at)
  const reviewed = new Set(run?.decisions.map((decision) => decision.photo_id))
  const libraryIds = new Set(library.map((photo) => photo.id))
  const deck = (run?.result.delete_candidates ?? []).filter((id) => libraryIds.has(id) || reviewed.has(id))
  const results = new Map(run?.result.photos.map((entry) => [entry.photo_id, entry]))
  const shortlistCount = run?.result.shortlist_count ?? 15
  const usesText = Boolean(run?.result.prompt || run?.result.preference_note)
  const shortlistTitle = usesText ? 'Prompt picks' : `Best ${shortlistCount}`
  const reviewQueue = deck.filter((id) => !reviewed.has(id)).map((id) => {
    const entry = results.get(id)
    return {
      ...photoById.get(id),
      id,
      label: photoById.get(id)?.filename ?? `Photo ${id}`,
      src: photoById.get(id)?.image_url,
      metrics: { ...entry.metrics, quality: entry.q_score, deleteScore: entry.d_score },
      reasonDetails: entry.reason_details,
      keeper: photoById.get(entry.keeper_photo_id),
      borderline: entry.borderline,
    }
  })

  useEffect(() => {
    let ignore = false
    async function loadGallery() {
      try {
        const session = await getSession()
        const [libraryData, runData] = await Promise.all([
          sessionApi(session.id, '/photos/demo', { method: 'POST' }),
          sessionApi(session.id, '/runs'),
        ])
        const lastRun = runData.runs[0]
        const restoredRun = lastRun && await sessionApi(session.id, `/runs/${lastRun.id}`)
        if (ignore) return
        setSessionId(session.id)
        setPhotos(libraryData.photos)
        setPreferenceNote(session.preference_note ?? '')
        setRun(restoredRun ?? null)
        setQuizOpen(session.profile.source === 'default' && !localStorage.getItem(`photobomb.quiz.${session.id}`))
      } catch (requestError) {
        if (!ignore) setError(requestError.message)
      } finally {
        if (!ignore) setPending('')
      }
    }
    loadGallery()
    return () => { ignore = true }
  }, [connectionAttempt])

  async function perform(label, action) {
    if (pending) return
    setPending(label)
    setError('')
    setMessage('')
    try {
      await action()
    } catch (requestError) {
      setError(requestError.message)
    } finally {
      setPending('')
    }
  }

  function closeQuiz() {
    localStorage.setItem(`photobomb.quiz.${sessionId}`, 'seen')
    setQuizOpen(false)
    setError('')
  }

  function saveQuiz(answers) {
    return perform('Saving preferences…', async () => {
      await sessionApi(sessionId, '/quiz', { method: 'POST', body: answers })
      closeQuiz()
    })
  }

  function savePreferenceNote(note) {
    return perform('Saving preferences…', async () => {
      const data = await sessionApi(sessionId, '/preference-note', { method: 'PUT', body: { note } })
      setPreferenceNote(data.preference_note)
      setPreferencesOpen(false)
    })
  }

  function upload(event) {
    const files = Array.from(event.target.files)
    event.target.value = ''
    if (!files.length) return
    if (files.length > MAX_PHOTOS) {
      setError(`Choose up to ${MAX_PHOTOS} photos per upload.`)
      return
    }
    const body = new FormData()
    for (const file of files) body.append('files', file)
    return perform('Adding photos…', async () => {
      const data = await sessionApi(sessionId, '/photos', { method: 'POST', body })
      setPhotos((current) => [...current, ...data.photos])
      setSelectedIds(new Set(data.photos.map((photo) => photo.id)))
      setSelecting(true)
      setMessage('Tap the sparkle button to analyze your selection.')
    })
  }

  function toggleSelection(id) {
    if (!selecting || pending) return
    const next = new Set(selectedIds)
    if (next.has(id)) next.delete(id)
    else if (next.size < MAX_PHOTOS) next.add(id)
    else {
      setError(`Select up to ${MAX_PHOTOS} photos per analysis.`)
      return
    }
    setError('')
    setSelectedIds(next)
  }

  function toggleSelectMode() {
    setSelecting(!selecting)
    setSelectedIds(new Set())
    setMessage('')
  }

  function optimize() {
    if (selectedIds.size === 0) {
      if (run) setView(canReview ? 'review' : 'shortlist')
      setError('')
      return
    }
    setError('')
    setAnalysisOpen(true)
  }

  function analyze(options) {
    return perform('Analyzing selected photos…', async () => {
      const nextRun = await sessionApi(sessionId, '/runs', {
        method: 'POST', body: { photo_ids: [...selectedIds], ...options },
      })
      setRun(nextRun)
      setAnalysisOpen(false)
      setSelectedIds(new Set())
      setSelecting(false)
      if (nextRun.review_photo_ids.length > 0) setView('review')
    })
  }

  function saveDecision(body) {
    return perform('Saving decision…', async () => {
      const data = await sessionApi(sessionId, `/runs/${run.id}/decisions`, { method: 'POST', body })
      setRun(data.run)
    })
  }

  function undoDecision() {
    return perform('Undoing decision…', async () => {
      const lastDecision = run.decisions.at(-1)
      const data = await sessionApi(sessionId, `/runs/${run.id}/decisions/${lastDecision.id}/undo`, { method: 'POST' })
      setRun(data.run)
    })
  }

  function confirmReview() {
    return perform('Confirming review…', async () => {
      const confirmed = await sessionApi(sessionId, `/runs/${run.id}/confirm`, { method: 'POST' })
      const deleted = new Set(confirmed.summary.delete_photo_ids)
      setRun(confirmed)
      setPhotos((current) => current.map((photo) => deleted.has(photo.id) && !photo.trashed_at
        ? { ...photo, trashed_at: confirmed.confirmed_at }
        : photo))
      setView(deleted.size ? 'trash' : 'library')
      setMessage(deleted.size ? 'Selected photos moved to Recently Deleted.' : 'Review saved.')
    })
  }

  function restore(photoId) {
    return perform('Restoring photo…', async () => {
      await sessionApi(sessionId, `/photos/${photoId}/restore`, { method: 'POST' })
      setPhotos((current) => current.map((photo) => photo.id === photoId ? { ...photo, trashed_at: null } : photo))
      setMessage('Photo restored to your library.')
    })
  }

  function requestDelete(photoIds, permanent = false) {
    setError('')
    setDeleteRequest({ photoIds, permanent })
  }

  function confirmDelete() {
    const { photoIds, permanent } = deleteRequest
    return perform('Deleting photos…', async () => {
      if (permanent) {
        const [id] = photoIds
        await sessionApi(sessionId, `/photos/${id}`, { method: 'DELETE' })
        setPhotos((current) => current.filter((photo) => photo.id !== id))
        setMessage('Photo permanently deleted.')
      } else {
        const data = await sessionApi(sessionId, '/photos/trash', { method: 'POST', body: { photo_ids: photoIds } })
        const moved = new Map(data.photos.map((photo) => [photo.id, photo.trashed_at]))
        setPhotos((current) => current.map((photo) => moved.has(photo.id)
          ? { ...photo, trashed_at: moved.get(photo.id) }
          : photo))
        setSelectedIds(new Set())
        setSelecting(false)
        setMessage(`Moved ${photoIds.length} ${photoIds.length === 1 ? 'photo' : 'photos'} to Recently Deleted.`)
      }
      setDeleteRequest(null)
    })
  }

  function showLibrary() {
    setError('')
    setMessage('')
    setView('library')
  }

  const deleteDialog = deleteRequest && (
    <DeletePhotosDialog
      count={deleteRequest.photoIds.length}
      permanent={deleteRequest.permanent}
      pending={Boolean(pending)}
      error={error}
      onCancel={() => { setDeleteRequest(null); setError('') }}
      onConfirm={confirmDelete}
    />
  )

  if (view === 'review' && run) {
    return (
      <SwipeReview
        key={reviewQueue[0]?.id ?? 'summary'}
        photos={reviewQueue}
        totalPhotos={deck.length}
        canUndo={run.can_undo}
        summary={run.summary}
        threshold={run.params.tau}
        pending={pending}
        error={error}
        onDecision={saveDecision}
        onUndo={undoDecision}
        onConfirm={confirmReview}
        onClose={showLibrary}
      />
    )
  }

  if (view === 'shortlist' || view === 'trash') {
    const isTrash = view === 'trash'
    const seenGroups = new Set()
    const seenHashes = new Set()
    const entries = isTrash ? trash : run.result.shortlist.flatMap((id) => {
      if (!libraryIds.has(id)) return []
      const photo = photoById.get(id)
      const group = results.get(id).cluster_id
      if (seenGroups.has(group) || seenHashes.has(photo.sha256)) return []
      seenGroups.add(group)
      seenHashes.add(photo.sha256)
      return [photo]
    })
    return (
      <section className="flex min-h-0 flex-1 flex-col bg-[#111113] text-white">
        <header className="flex shrink-0 items-center gap-3 border-b border-white/10 p-5">
          <button className={toolbarButton} type="button" aria-label="Back to Library" onClick={showLibrary} disabled={Boolean(pending)}>
            <ArrowLeft size={18} aria-hidden="true" />
          </button>
          <h1 className="m-0 text-[18px] font-semibold">{isTrash ? 'Recently Deleted' : shortlistTitle}</h1>
        </header>
        {!isTrash && (
          <div className="shrink-0 px-4 pt-3 text-[13px] text-white/70">
            <p className="m-0">{entries.length} of {shortlistCount} requested photos</p>
            <p className="m-0 mt-1">{results.size} analyzed · one pick per group of similar photos</p>
            {run.result.prompt && <p className="m-0 mt-1 line-clamp-2 break-words">{run.result.prompt}</p>}
            {run.result.prompt_model && <p className="m-0 mt-1">Ranked by visual match and photo preferences</p>}
            {run.result.prompt_criteria?.length > 0 && <p className="m-0 mt-1 break-words">{run.result.prompt_criteria.join(' · ')}</p>}
          </div>
        )}
        <ul className="m-0 grid flex-1 list-none content-start grid-cols-2 gap-3 overflow-y-auto p-4">
          {entries.map((photo) => (
            <li key={photo.id} className="overflow-hidden rounded-xl bg-white/5">
              <img className="aspect-square w-full object-cover" src={photo.thumbnail_url} alt={photo.filename} loading="lazy" />
              <div className="p-2 text-[12px]">
                <p className="m-0 truncate">{photo.filename}</p>
                {isTrash ? (
                  <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
                    <button className="font-semibold text-[#82b9ff] disabled:opacity-50" type="button" onClick={() => restore(photo.id)} disabled={Boolean(pending)}>
                      Restore<span className="sr-only"> {photo.filename}</span>
                    </button>
                    <button className="font-semibold text-red-300 disabled:opacity-50" type="button" onClick={() => requestDelete([photo.id], true)} disabled={Boolean(pending)}>
                      Delete permanently<span className="sr-only"> {photo.filename}</span>
                    </button>
                  </div>
                ) : (
                  <p className="m-0 mt-1 text-white/65">Quality {Math.round(results.get(photo.id).q_score * 100)}%</p>
                )}
              </div>
            </li>
          ))}
        </ul>
        {entries.length === 0 && <p className="px-5 text-center text-white/70">{isTrash ? 'No recently deleted photos.' : 'No photos match the prompt.'}</p>}
        {!deleteRequest && (error || pending || message) && <p role={error ? 'alert' : 'status'} className="px-4 pb-4 text-center text-[13px] text-white/75">{error || pending || message}</p>}
        {deleteDialog}
      </section>
    )
  }

  const canReview = Boolean(run && !run.confirmed_at && deck.length)
  const suggestionCount = deck.filter((id) => !results.get(id)?.borderline).length
  const analyzing = pending === 'Analyzing selected photos…'

  return (
    <>
      <GalleryHeader
        photosCount={library.length}
        analyzing={analyzing}
        canReview={canReview}
        hasResults={Boolean(run)}
        reviewCount={reviewQueue.length}
        selectedCount={selectedIds.size}
        selecting={selecting}
        disabled={Boolean(pending) || !sessionId}
        onOptimizerClick={optimize}
        onSelectModeToggle={toggleSelectMode}
      />
      <input ref={photoInput} type="file" aria-label="Choose photos" accept="image/*,.heic,.heif" multiple hidden onChange={upload} />
      {library.length ? (
        <PhotoGrid photos={library} selectedIds={selectedIds} selecting={selecting} onPhotoClick={toggleSelection} />
      ) : (
        <div className="flex flex-1 flex-col items-center justify-center px-7 text-center text-white">
          {sessionId && (
            <button className="flex items-center gap-2 rounded-full bg-[#007aff] px-4 py-3 text-[14px] font-semibold disabled:opacity-45" type="button" disabled={Boolean(pending)} onClick={() => photoInput.current.click()}>
              <ImagePlus size={18} aria-hidden="true" /> Add photos
            </button>
          )}
          {!sessionId && !pending && (
            <button className={toolbarButton} type="button" onClick={() => {
              setError('')
              setPending('Connecting to photo server…')
              setConnectionAttempt((attempt) => attempt + 1)
            }}>Try again</button>
          )}
        </div>
      )}
      {!analysisOpen && !preferencesOpen && !deleteRequest && (pending || error || message) && <p className="m-0 shrink-0 px-4 py-2 text-center text-[13px] text-white/85" role={error ? 'alert' : 'status'}>{error || pending || message}</p>}
      {selecting ? (
        <SelectionFooter
          selectedCount={selectedIds.size}
          disabled={Boolean(pending)}
          onSelectAll={() => setSelectedIds(new Set(library.slice(0, MAX_PHOTOS).map((photo) => photo.id)))}
          onDelete={() => requestDelete([...selectedIds])}
        />
      ) : sessionId && (
        <footer className="flex shrink-0 flex-col gap-3 border-t border-white/10 bg-[#141416] px-4 py-3 text-white">
          {run && (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="m-0 text-[13px] text-white/75">
                {run.confirmed_at ? 'Review complete' : suggestionCount > 0 ? `${suggestionCount} suggested for cleanup` : 'No photos suggested for deletion'}
              </p>
              <div className="flex gap-2">
                {canReview && <button className={toolbarButton} type="button" disabled={Boolean(pending)} onClick={() => setView('review')}>{reviewQueue.length ? 'Review' : 'Finish review'}</button>}
                <button className={toolbarButton} type="button" disabled={Boolean(pending)} onClick={() => setView('shortlist')}>{shortlistTitle}</button>
              </div>
            </div>
          )}
          <div className="flex flex-wrap items-center justify-between gap-2">
            {library.length > 0 && <button className={toolbarButton} type="button" disabled={Boolean(pending)} onClick={() => photoInput.current.click()}>Add photos</button>}
            <button className={toolbarButton} type="button" disabled={Boolean(pending)} onClick={() => { setError(''); setPreferencesOpen(true) }}>Preferences</button>
            <button className={toolbarButton} type="button" disabled={Boolean(pending)} onClick={() => { setMessage(''); setError(''); setView('trash') }}>Recently Deleted</button>
          </div>
        </footer>
      )}
      {quizOpen && <PreferenceQuiz photos={quizPhotos} onClose={closeQuiz} onSave={saveQuiz} pending={Boolean(pending)} error={error} />}
      {deleteDialog}
      {preferencesOpen && (
        <PhotoPreferences
          initialNote={preferenceNote}
          pending={Boolean(pending)}
          error={error}
          onClose={() => { setPreferencesOpen(false); setError('') }}
          onSave={savePreferenceNote}
          onEditQuiz={() => { setPreferencesOpen(false); setQuizOpen(true); setError('') }}
        />
      )}
      {analysisOpen && (
        <AnalysisOptions
          selectedCount={selectedIds.size}
          previous={run?.result}
          preferenceNote={preferenceNote}
          pending={analyzing}
          error={error}
          onClose={() => { setAnalysisOpen(false); setError('') }}
          onAnalyze={analyze}
        />
      )}
    </>
  )
}
