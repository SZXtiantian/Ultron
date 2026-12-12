"""Generic single-transfer App. All I/O including verification is delegated to native SDK calls."""
from math import dist


async def run(sdk, before, source_id, destination_id, retries=2, context=None):
    attempts, changes, evidence = [], [], []
    progress = dict(source_id=source_id, destination_id=destination_id, attempts=attempts)

    def finish(reason, verified=False):
        return dict(status='completed' if verified else 'handoff_required',
                    effect_verified=verified, criterion='supported_by', verifier='evidence.verify',
                    failure_type=reason, evidence_refs=evidence, progress=progress,
                    local_adaptations=changes, handoff_required=not verified)

    if type(retries) is not int or not 0 <= retries <= context.execution['budget']['max_local_retries']:
        return finish('invalid_retry_budget')
    if source_id == destination_id:
        return finish('not_distinct')

    async def move(point):
        return await sdk.robot.move_tip(position_m=point['position_m'], orientation_xyzw=point['orientation_xyzw'],
                                        speed_scale=point['speed_scale'])

    async def verify(**kwargs):
        for _ in range(2):
            frame = await sdk.robot.snapshot()
            op = await sdk.submit(sdk.evidence.verify(artifact_id=frame.artifact_id, **kwargs))
            result = await sdk.wait(op)
            evidence.append(op.id)
            if result['status']=='FAIL' and result.get('method')=='vlm' and kwargs['effect']=='payload_held':
                # A single view can confuse a pivoting payload with one resting on the table.
                if not _:
                    continue
            if result['status'] != 'UNKNOWN':
                break
        return result['status'], op.id

    async with context.scope(sdk, 'transfer'):
        feedback = None
        reverse = None
        for index in range(min(retries,2)+1):
            if index==1 and feedback and attempts[-1].get('failed_contact')=='pickup':
                # Bind both old surfaces before resolving any new instances on this frame.
                for key in (source_id,destination_id):
                    await sdk.perception.locate(before=before,object_id=key,confirm_stationary=True)
            state = await sdk.robot.gripper_state()
            if not state.simulated or state.opening < .95:
                return finish('open_gripper_required')
            obj = await sdk.perception.locate(before=before, object_id=source_id)
            dst = await sdk.perception.locate(before=before, object_id=destination_id)
            if (obj.get('object_id'), dst.get('object_id')) != (source_id, destination_id):
                if reverse is None:
                    return finish('identity_unresolved')
                # An inspected, confirmed miss can occlude the target or the support.
                # Retrace the acknowledged approach only when the view actually failed.
                # Do not do this after transport, unconfirmed release, or a lost receipt.
                for waypoint in reverse:
                    step = await move(waypoint)
                    if not step.target_reached:
                        return finish('visibility_retreat_missed')
                changes.append('restore_view')
                before = (await sdk.robot.snapshot()).artifact_id
                obj = await sdk.perception.locate(before=before, object_id=source_id)
                dst = await sdk.perception.locate(before=before, object_id=destination_id)
                if (obj.get('object_id'), dst.get('object_id')) != (source_id, destination_id):
                    return finish('identity_unresolved')
            reverse = None
            request = sdk.grasp.plan(before=before, instance_id=obj['instance_id'],
                                     destination_id=dst['instance_id'], top_k=5, recovery_from=feedback)
            plan = await request
            if plan.get('status') != 'PASS' or 'operation_plan' not in plan:
                return finish(plan.get('reason','no_path'))
            if feedback and plan.get('recovery_operation') != feedback:
                return finish('feedback_not_bound')
            path = plan['operation_plan']
            if path.get('trajectory_check') != 'sampled_urdf_depth':
                return finish('incomplete_path_check')
            goal = path['contact']
            old = [a for a in attempts if a.get('failed_contact')]
            relative = [x-y for x,y in zip(goal['position_m'],obj['center_m'])]
            depth_resolution = plan.get('depth_resolution_m',.008)
            mode=plan.get('retry_mode','full' if feedback else 'initial')
            for a in old:
                if mode=='fast' and a.get('candidate')==plan.get('previous_candidate_id'):
                    if path['candidate_id']==a.get('candidate'):return finish('contact_repeated')
                    continue
                if (dist(relative,a['relative_m']) < .008 and
                        abs(relative[2]-a['relative_m'][2]) < max(depth_resolution,a['depth_resolution_m']) and
                        abs(sum(x*y for x,y in zip(goal['orientation_xyzw'],a['orientation']))) > .992):
                    return finish('contact_repeated')
            attempt = dict(candidate=path.get('candidate_id'),relative_m=relative,depth_resolution_m=depth_resolution,
                           orientation=goal['orientation_xyzw'],feedback=feedback,stage='approach')
            attempt.update(retry_mode=mode,family_id=plan.get('family_id'),
                           failed_operation_id=feedback,previous_candidate_id=plan.get('previous_candidate_id') or (old[-1]['candidate'] if old else None),
                           retry_candidate_id=path.get('candidate_id') if feedback else None,
                           graspgenx_calls=plan.get('inference_batches'))
            attempts.append(attempt)
            if feedback:
                changes.append('reselect_contact')
            vantage = await sdk.robot.arm_pose()
            arrival = await move(path['approach'])
            if not arrival.target_reached:
                return finish('approach_missed')
            # Re-establish identity before descending. Never treat a stale pose as a fresh observation.
            pre = await sdk.robot.snapshot()
            check = await sdk.perception.locate(before=pre.artifact_id, object_id=source_id, confirm_stationary=True)
            tol = min(.005, min(obj['extent_m'][:2])/6)
            if check.get('confirmed_id') != source_id or check.get('reference') != obj['instance_id']:
                current = await sdk.perception.locate(before=pre.artifact_id, object_id=source_id)
                if current.get('object_id') != source_id:
                    return finish('pregrasp_occlusion_or_identity_loss')
                if dist(current['center_m'],obj['center_m']) > tol:
                    if index == retries:
                        return finish('target_displaced')
                    # The approach itself may hide the support. A moved target invalidates
                    # the plan. Restore the measured open-hand view before replacing both bindings.
                    changes.append('remeasure')
                    back=await move(dict(position_m=vantage.position_m,orientation_xyzw=vantage.orientation_xyzw,
                                         speed_scale=path['approach']['speed_scale']))
                    if not back.target_reached:
                        return finish('visibility_retreat_missed')
                    before=(await sdk.robot.snapshot()).artifact_id
                    continue
            attempt['stage'] = 'contact'
            contact = await move(goal)
            # Only settle an acknowledged small residual inside the checked corridor.
            accuracy = min(tol, plan.get('robustness',{}).get('position_probe_m',tol))
            if (contact.command_completed and contact.translation_error_m <= tol and
                    contact.rotation_error_rad <= .01 and contact.translation_error_m > accuracy):
                changes.append('bounded_pose_correction')
                contact = await move(goal)
            if (not contact.target_reached or contact.translation_error_m > accuracy or
                    contact.rotation_error_rad > .01):
                return finish('contact_pose_missed')
            grip = await sdk.robot.set_gripper(opening=0., settle_steps=path['close_steps'])
            if not grip.command_completed or not grip.stable:
                return finish('gripper_unsettled')
            for stage in ('inspection','clearance','transit','release'):
                if stage not in path:
                    continue
                attempt['stage'] = stage
                receipt = await move(path[stage])
                if not receipt.target_reached:
                    return finish(stage+'_pose_missed')
                if stage=='release':
                    break
                verdict, ref = await verify(effect='payload_held', target=obj['name'],
                                            before_artifact_id=before, instance_id=obj['instance_id'])
                attempt[stage] = dict(verdict=verdict, operation=ref)
                if verdict=='UNKNOWN':
                    return finish('retention_unknown')
                if verdict=='FAIL':
                    attempt['failed_contact'] = 'pickup' if stage=='inspection' else 'transport_loss'
                    feedback = ref
                    if stage=='inspection' and receipt.position_m[2] <= arrival.position_m[2]:
                        # Undo the clear segment to the recorded pre-approach view, never a home pose.
                        reverse = [path['approach'],dict(position_m=vantage.position_m,
                                   orientation_xyzw=vantage.orientation_xyzw,speed_scale=path['approach']['speed_scale'])]
                    break
            if attempt.get('failed_contact'):
                if index == retries or mode=='full':
                    return finish('exhausted_contacts')
                opened = await sdk.robot.set_gripper(opening=1.)
                if not opened.target_reached:
                    return finish('reopen_failed')
                before = (await sdk.robot.snapshot()).artifact_id
                continue
            opened = await sdk.robot.set_gripper(opening=1.)
            if not opened.target_reached:
                return finish('release_unconfirmed')
            retreat = await move(path['retreat'])
            if not retreat.target_reached:
                return finish('retreat_missed')
            verdict, ref = await verify(effect='supported_by',target=obj['name'],instance_id=source_id,
                                        destination_id=destination_id)
            attempt['support'] = dict(verdict=verdict,operation=ref)
            return finish('none' if verdict=='PASS' else 'support_'+verdict.lower(),verdict=='PASS')
    return finish('exhausted_contacts')
