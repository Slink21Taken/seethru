// "Following up on $WIF" chip under the search box, with a clear control.
// Memory is kept in sessionStorage only (see useConversation.js). When there is
// nothing to follow up on yet, a one-line hint keeps the row's height so the
// layout does not jump when the first answer arrives.

import AgentIcon from './AgentIcon'
import Icon from '../components/Icon'
import { describeContext } from './conversationModel'

export default function FollowUpContext({ conversation, onClear, showHint }) {
  const label = describeContext(conversation)
  const turns = conversation.turns.length
  if (!label && turns === 0) {
    if (!showHint) return null
    return (
      <p className="ag-ctx ag-ctx-hint">
        <AgentIcon name="reply" size={14} />
        Tip: after an answer, ask a follow-up such as “compare it with BONK”. Sentinel remembers the last token for this tab.
      </p>
    )
  }
  return (
    <div className="ag-ctx" role="group" aria-label="Conversation memory">
      <span className="ag-ctx-chip">
        <AgentIcon name="reply" size={14} />
        <span className="ag-ctx-text">{label ?? 'Continuing your last question'}</span>
        <button type="button" className="ag-ctx-clear" onClick={onClear} aria-label="Clear conversation memory and start fresh" title="Start fresh">
          <Icon name="close" size={14} />
        </button>
      </span>
      <span className="ag-ctx-note">Remembered in this tab only · {turns} {turns === 1 ? 'turn' : 'turns'} sent with your next question</span>
    </div>
  )
}
