import React, { useState, useRef, useLayoutEffect } from 'react';
import { condenseDocument, convertDocument, digestDocument, newId, QUICK_SKILL_ASK, shrinkImage } from '../client';
import '../styles/ChatInput.css';

const MAX_FILES = 5;
const DEFAULT_ASK = 'Summarize the attached document.';
const IMAGE_ASK = 'Describe the attached image.';
// The harness takes at most 4 pictures in one message.
const MAX_MESSAGE_IMAGES = 4;
const isImage = file => file.type?.startsWith('image/');

// While a reply is streaming, the send button becomes a Stop button and the
// textarea is disabled so the user can't fire overlapping requests.
// Documents are converted to text as soon as they are attached, so the chip shows
// progress and size before anything is sent.
// When the profile's model takes images (maxImages > 0), pictures can be picked, dropped or
// pasted; they are shrunk in the browser and shown as thumbnails before sending.
// After an answer, quickSkills adds one-click buttons that run a skill on that answer for
// one turn; anything typed in the box goes along as extra instructions.
function ChatInput({ onSendMessage, onStop, isStreaming = false, profile, docs, maxImages = 0, condense = false, quickSkills = [] }) {
  const [text, setText] = useState('');
  const [files, setFiles] = useState([]); // {id, name, state: converting|digesting|ready|error, …}
  const [images, setImages] = useState([]); // {id, name, state: shrinking|ready|error, url?, error?}
  const [dragging, setDragging] = useState(false);
  const input = useRef(null);
  const picker = useRef(null);
  const canDocs = docs?.types?.length > 0;
  const imageLimit = Math.min(maxImages, MAX_MESSAGE_IMAGES);
  const canAttach = (canDocs || imageLimit > 0) && !!profile;
  const accept = [...(canDocs ? docs.types : []), ...(imageLimit > 0 ? ['image/*'] : [])].join(',');

  // Grow with the draft up to the CSS max-height, then scroll.
  useLayoutEffect(() => {
    const el = input.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${el.scrollHeight}px`;
  }, [text]);

  const update = (id, change) => setFiles(list => list.map(f => f.id === id ? {...f, ...change} : f));

  // Pictures go to addImages when this profile takes them; everything else is a document.
  function attach(picked) {
    const all = [...picked];
    const pictures = imageLimit > 0 ? all.filter(isImage) : [];
    if (pictures.length) addImages(pictures);
    const rest = all.filter(f => !pictures.includes(f));
    if (rest.length) attachDocuments(rest);
  }

  async function addImages(picked) {
    const room = Math.max(imageLimit - images.length, 0);
    const entries = picked.slice(0, room).map(file => ({file, chip: {id: newId(), name: file.name || 'Pasted image', state: 'shrinking'}}));
    const extra = picked.length > room ? [{id: newId(), name: `${picked.length - room} more`, state: 'error', error: `Up to ${imageLimit} image${imageLimit === 1 ? '' : 's'} per message`}] : [];
    setImages(list => [...list, ...entries.map(e => e.chip), ...extra]);
    for (const {file, chip} of entries) {
      try {
        const {url} = await shrinkImage(file);
        setImages(list => list.map(i => i.id === chip.id ? {...i, state: 'ready', url} : i));
      } catch (e) { setImages(list => list.map(i => i.id === chip.id ? {...i, state: 'error', error: e.message} : i)); }
    }
  }

  // A pasted screenshot arrives as a file on the clipboard; pasted text is left alone.
  function paste(e) {
    if (imageLimit <= 0 || isStreaming) return;
    const pictures = [...(e.clipboardData?.files || [])].filter(isImage);
    if (!pictures.length) return;
    e.preventDefault();
    addImages(pictures);
  }

  // Every picked file gets a chip at once; conversions then run one at a time so a batch
  // never floods the converter.
  async function attachDocuments(picked) {
    if (!canDocs) {
      setFiles(list => [...list, {id: newId(), name: picked[0].name, state: 'error', error: imageLimit > 0 ? 'Only images can be attached here' : "Can't attach files here"}]);
      return;
    }
    const room = Math.max(MAX_FILES - files.length, 0);
    const entries = [...picked].slice(0, room).map(file => {
      const suffix = file.name.includes('.') ? '.' + file.name.split('.').pop().toLowerCase() : '';
      const error = !docs.types.includes(suffix) ? `Can't read ${suffix || 'this'} files; use ${docs.types.join(' ')}`
        : file.size > docs.max_bytes ? `Larger than ${Math.round(docs.max_bytes / 1048576)} MB` : '';
      return {file, chip: {id: newId(), name: file.name, state: error ? 'error' : 'queued', error}};
    });
    const extra = picked.length > room ? [{id: newId(), name: `${picked.length - room} more`, state: 'error', error: `Up to ${MAX_FILES} documents per message`}] : [];
    setFiles(list => [...list, ...entries.map(e => e.chip), ...extra]);
    for (const {file, chip} of entries.filter(e => e.chip.state === 'queued')) {
      update(chip.id, {state: 'converting'});
      try {
        const doc = await convertDocument(file, profile);
        update(chip.id, {state: 'ready', ...doc});
        // A log too large to send whole comes back already condensed by the harness.
        if (condense && !doc.condensed && /\.(log|txt|evtx)$/i.test(file.name)) await condenseLog(chip.id, doc);
      } catch (e) { update(chip.id, {state: 'error', error: e.message}); }
    }
  }

  // A log is condensed right after it is read; the original stays on the chip so the
  // user can switch back before sending. A failure leaves the original in place.
  async function condenseLog(id, doc) {
    update(id, {state: 'condensing'});
    try {
      const short = await condenseDocument(doc, profile);
      const original = {text: doc.text, chars: doc.chars, tokens: doc.tokens, fits: doc.fits};
      update(id, short ? {state: 'ready', text: short.text, chars: short.chars, tokens: short.tokens, fits: short.fits, condensed: short.condensed, original, useOriginal: false}
        : {state: 'ready'});
    } catch (e) { update(id, {state: 'ready', error: e.message}); }
  }

  // Switch a condensed log between its condensed and original text.
  function toggleOriginal(f) {
    const other = f.useOriginal ? f.shortened : f.original;
    const current = {text: f.text, chars: f.chars, tokens: f.tokens, fits: f.fits};
    update(f.id, {...other, ...(f.useOriginal ? {original: current} : {shortened: current}), useOriginal: !f.useOriginal});
  }

  async function digest(file) {
    update(file.id, {state: 'digesting', part: 0, of: 0});
    try {
      const doc = await digestDocument(file, profile, e => e.part && update(file.id, {part: e.part, of: e.of}));
      update(file.id, {state: 'ready', ...doc});
    } catch (e) { update(file.id, {state: 'ready', error: e.message}); }
  }

  const ready = files.filter(f => f.state === 'ready');
  const readyImages = images.filter(i => i.state === 'ready');
  const waiting = files.some(f => ['queued', 'converting', 'condensing', 'digesting'].includes(f.state)) || images.some(i => i.state === 'shrinking');
  const tooLong = ready.some(f => !f.fits);
  const idle = !isStreaming && !waiting && !tooLong;
  const canSend = idle && (text.trim() || ready.length > 0 || readyImages.length > 0);

  // oneShot: a quick skill button's workflow, used for this message only.
  const submit = (fallback, oneShot) => {
    const attachments = ready.map(({name, text: body, chars, tokens, digest: isDigest}) => ({name, text: body, chars, tokens, digest: !!isDigest}));
    onSendMessage(text.trim() ? text : fallback, attachments, oneShot, readyImages.map(i => i.url));
    setText(''); setFiles([]); setImages([]);
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    if (canSend) submit(ready.length ? DEFAULT_ASK : IMAGE_ASK);
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      handleSubmit(e);
    }
  };

  const attachLabel = canDocs && imageLimit > 0 ? 'Attach a document or image' : canDocs ? 'Attach a document' : 'Attach an image';
  const drop = canAttach && !isStreaming ? {
    onDragOver: e => { e.preventDefault(); setDragging(true); },
    onDragLeave: () => setDragging(false),
    onDrop: e => { e.preventDefault(); setDragging(false); attach(e.dataTransfer.files); },
  } : {};

  return (
    <form className={`chat-input-form glass-panel ${files.length || images.length ? 'has-files' : ''} ${dragging ? 'dragging' : ''}`} onSubmit={handleSubmit} {...drop}>
      {images.length > 0 && (
        <ul className="image-list" aria-label="Attached images">
          {images.map(i => (
            <li key={i.id} className={`image-chip ${i.state}`}>
              {i.state === 'ready' && <img src={i.url} alt={i.name}/>}
              {i.state === 'shrinking' && <span className="working-dots" aria-label="Preparing image"><span></span><span></span><span></span></span>}
              {i.state === 'error' && <span className="attachment-error" title={i.name}>{i.error}</span>}
              {i.state !== 'shrinking' && (
                <button type="button" className="attachment-remove" aria-label={`Remove ${i.name}`} onClick={() => setImages(list => list.filter(x => x.id !== i.id))}>×</button>
              )}
            </li>
          ))}
        </ul>
      )}
      {files.length > 0 && (
        <ul className="attachment-list" aria-label="Attached documents">
          {files.map(f => (
            <li key={f.id} className={`attachment-chip ${f.state} ${f.state === 'ready' && !f.fits ? 'too-long' : ''}`}>
              <span className="attachment-name" title={f.name}>{f.name}</span>
              <span className="attachment-info">
                {f.state === 'queued' && 'Queued'}
                {f.state === 'converting' && <><span className="working-dots" aria-hidden="true"><span></span><span></span><span></span></span>Converting…</>}
                {f.state === 'digesting' && <><span className="working-dots" aria-hidden="true"><span></span><span></span><span></span></span>{f.of ? `Summarizing part ${f.part} of ${f.of}…` : 'Preparing…'}</>}
                {f.state === 'condensing' && <><span className="working-dots" aria-hidden="true"><span></span><span></span><span></span></span>Condensing log…</>}
                {f.state === 'ready' && `${f.digest ? 'Digest · ' : ''}${f.condensed && !f.useOriginal ? `Condensed ${f.condensed.lines_in.toLocaleString()} → ${f.condensed.lines_out.toLocaleString()} lines · ` : ''}~${f.tokens?.toLocaleString()} tokens`}
                {f.state === 'error' && <span className="attachment-error">{f.error}</span>}
              </span>
              {f.state === 'ready' && !f.fits && (
                <span className="attachment-warn">Too long for this chat.
                  <button type="button" className="link-btn" onClick={() => digest(f)}>Summarize in sections</button>
                </span>
              )}
              {f.state === 'ready' && f.condensed && !f.digest && f.original && (
                <button type="button" className="link-btn" onClick={() => toggleOriginal(f)}>{f.useOriginal ? 'Use condensed' : 'Use original'}</button>
              )}
              {f.state === 'ready' && f.condensed && !f.original && f.original_chars && (
                <span className="attachment-warn">Original ({f.original_chars.toLocaleString()} characters) is too large to send.</span>
              )}
              {f.state === 'ready' && f.error && <span className="attachment-error">{f.error}</span>}
              {f.state === 'ready' && f.partial && <span className="attachment-warn">Some pages could not be read.</span>}
              {(f.state === 'ready' || f.state === 'error') && (
                <button type="button" className="attachment-remove" aria-label={`Remove ${f.name}`} onClick={() => setFiles(list => list.filter(x => x.id !== f.id))}>×</button>
              )}
            </li>
          ))}
        </ul>
      )}

      {quickSkills.length > 0 && !isStreaming && (
        <div className="quick-skills" role="group" aria-label="Run a skill on the last answer">
          <span className="quick-skills-label">Run on last answer</span>
          {quickSkills.map(s => (
            <button key={s.value} type="button" className="quick-skill" disabled={!idle}
              title={`${s.hint ? s.hint + '\n' : ''}Runs once on the last answer. Type a note first to add instructions.`}
              onClick={() => submit(QUICK_SKILL_ASK, s.value)}>{s.label}</button>
          ))}
        </div>
      )}

      <div className="chat-input-row">
        {canAttach && (
          <>
            <button type="button" className="action-btn attach-btn" title={attachLabel} aria-label={attachLabel}
              disabled={isStreaming || ((!canDocs || files.length >= MAX_FILES) && images.length >= imageLimit)} onClick={() => picker.current?.click()}>
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"></path>
              </svg>
            </button>
            <input ref={picker} type="file" multiple hidden accept={accept}
              onChange={e => { attach(e.target.files); e.target.value = ''; }}/>
          </>
        )}
        <textarea
          ref={input}
          aria-label="Message"
          className="text-input"
          placeholder={isStreaming ? 'Waiting for response…' : ready.length || readyImages.length ? 'Optional question…' : 'Send a message...'}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={handleKeyDown}
          onPaste={paste}
          rows="1"
          disabled={isStreaming}
        />

        {isStreaming ? (
          <button
            type="button"
            className="action-btn stop-btn active"
            title="Stop generating"
            onClick={onStop}
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" stroke="none">
              <rect x="6" y="6" width="12" height="12" rx="2"></rect>
            </svg>
          </button>
        ) : (
          <button
            type="submit"
            aria-label="Send message"
            className={`action-btn send-btn ${canSend ? 'active' : ''}`}
            disabled={!canSend}
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <line x1="22" y1="2" x2="11" y2="13"></line>
              <polygon points="22 2 15 22 11 13 2 9 22 2"></polygon>
            </svg>
          </button>
        )}
      </div>
    </form>
  );
}

export default ChatInput;
