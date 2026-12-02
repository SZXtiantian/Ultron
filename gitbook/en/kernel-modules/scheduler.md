# Scheduling, ACBs and resources

## Tasks and operations

Each accepted script has an ACB containing conversation/request identity, source hash, graph, process, deadlines, state and results. Multiple conversations can own active ACBs. The Kernel owns workers; exiting the client detaches by default.

AST validation builds a source-mapped structured IR/DAG with guards, order and data dependencies. The Kernel checks node activation and branch decisions. SDK operations inside Apps expand the runtime operation graph. Ordinary await order is preserved; explicit submit/after/wait enables operation concurrency.

## Policies

| Setting | Behavior |
| --- | --- |
| scheduling="fifo" | Conflicting requests retain arrival order; independent operations may run concurrently |
| scheduling="fair" | Equal-weight conversation rotation among feasible requests, with aging |

Worker admission and SDK resource waiting use these policies. Physical operations are not time-sliced. Defaults allow 4 workers, 64 active ACBs and 512 SDK operations per ACB. Resource ownership also has an in-flight lease limit.

## Resources

Services declare resource needs; complete sets are granted atomically. Capacity supports compute/model slots. Physical robot/mock resources remain capacity one. Real robot operations conservatively share arm/gripper/camera/base conflicts. VLA is not yet integrated and must eventually declare separate acquisition, inference and actuation demands.

Trusted Apps may declare resource_scopes and acquire phase leases through AppContext.scope. pick_block uses a phase lease to prevent interleaved tasks from changing its observation/action state. Individual SDK operations remain scheduled and feedback is rechecked.

## Lifecycle and stopping

```text
queued → running → finalizing → succeeded / failed
queued / running → cancelling → finalizing → cancelled / cleanup_failed
unfinished at Kernel restart → interrupted; never automatically resumed
```

queue_timeout bounds dependency/worker waiting; task_timeout bounds script execution. Operations have separate deadlines. Stop revokes submissions, terminates workers and Linux process groups, cancels backend work and waits for cleanup. Client model requests use owned transport processes sharing the llm resource with SDK calls. Closing local I/O cannot guarantee upstream billing cancellation.

Unknown physical completion persistently quarantines resources instead of declaring hardware stopped. General emergency stop, automatic homing and release are not implemented. After physical verification, an operator may run `agentic reset-resource NAME --verified-stopped`; a still-held resource cannot be reset.

## Inspection

```bash
agentic tasks --json
agentic task-status ACB_ID --json
agentic resources --json
agentic cancel ACB_ID
agentic stop-conversation CONVERSATION_ID
```

Sequenced events identify conversations, ACBs and operations. Resume by cursor, or recover from snapshots after an event-window gap. Terminal facts remain on disk after active processes and credentials are reclaimed.
