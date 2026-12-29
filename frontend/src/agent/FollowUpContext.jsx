// "Following up on $WIF" under the search box, with a clear control. The memory ends with "New check" or a reload
// (see useConversation.js).

import AgentIcon from './AgentIcon'
import Icon from '../components/Icon'
import { describeContext } from './conversationModel'

export default function FollowUpContext({ conversation, onClear }) {
  if (conversation.turns.length === 0) return null
  return (
    <div className="ag-ctx" role="group" aria-label="What the next question builds on">
      <span className="ag-ctx-chip">
        <AgentIcon name="reply" size={14} />
        <span className="ag-ctx-text">{describeContext(conversation) ?? 'Following up on your last question'}</span>
        <button type="button" className="ag-ctx-clear" onClick={onClear} aria-label="Forget this and start fresh" title="Start fresh">
          <Icon name="close" size={14} />
        </button>
      </span>
    </div>
  )
}
