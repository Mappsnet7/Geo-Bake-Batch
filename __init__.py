bl_info = {
    "name": "Geo Bake Batch",
    "author": "you",
    "version": (0, 2, 0),
    "blender": (4, 1, 0),
    "location": "3D View > N-panel > Geo Bake Batch",
    "category": "Object",
    "description": "Batch tools for Geometry Nodes bakes: Bake Missing, Rebake All, Clear Cache."
}

import bpy
from bpy.types import Operator, Panel
from bpy.props import BoolProperty
from contextlib import contextmanager


def status_text_set(context, text):
    """Set workspace status text in a way that works across Blender versions."""
    workspace = getattr(context, "workspace", None)
    if workspace and hasattr(workspace, "status_text_set"):
        workspace.status_text_set(text)
        return
    wm = getattr(context, "window_manager", None)
    if wm and hasattr(wm, "status_text_set"):
        wm.status_text_set(text)


def iter_bakes(objs):
    for obj in objs:
        for mod in obj.modifiers:
            if mod.type == 'NODES' and hasattr(mod, "bakes"):
                for bake in mod.bakes:
                    yield obj, mod, bake


def bake_has_cache(bake):
    try:
        return len(bake.data_blocks) > 0
    except Exception:
        return False


@contextmanager
def active_object(ctx, obj):
    view_layer = ctx.view_layer
    prev_active = view_layer.objects.active
    prev_selected = list(ctx.selected_objects)
    try:
        for selected in prev_selected:
            selected.select_set(False)
        obj.select_set(True)
        view_layer.objects.active = obj
        yield
    finally:
        for scene_obj in ctx.scene.objects:
            scene_obj.select_set(False)
        for selected in prev_selected:
            selected.select_set(True)
        if prev_active:
            view_layer.objects.active = prev_active


def collect_objects(ctx):
    return list(ctx.selected_editable_objects)


def make_job_list(ctx, mode):
    # mode: "MISSING", "REBAKE", "DELETE"
    objects = collect_objects(ctx)
    jobs = []
    for obj, mod, bake in iter_bakes(objects):
        has_cache = bake_has_cache(bake)
        if mode == "MISSING" and has_cache:
            continue
        if mode == "DELETE" and not has_cache:
            continue
        jobs.append((obj, mod, bake))
    return jobs


class GBB_OT_batch_base(Operator):
    bl_options = {'REGISTER', 'UNDO'}

    force_rebake: BoolProperty(
        name="Force Rebake",
        default=False
    )
    delete_only: BoolProperty(
        name="Delete Cache Only",
        default=False
    )

    _timer = None
    _jobs = None
    _done = 0
    _total = 0

    def invoke(self, context, event):
        if not bpy.data.is_saved:
            self.report({'ERROR'}, "Save the .blend file before running the batch bake.")
            return {'CANCELLED'}

        mode = "REBAKE" if self.force_rebake else ("DELETE" if self.delete_only else "MISSING")
        self._jobs = make_job_list(context, mode)
        self._total = len(self._jobs)
        if self._total == 0:
            msg = {
                "MISSING": "Nothing to bake: all Geometry Nodes caches are present.",
                "REBAKE": "Nothing to rebake: no Geometry Nodes caches found.",
                "DELETE": "Nothing to delete: no Geometry Nodes caches found."
            }[mode]
            self.report({'INFO'}, msg)
            return {'CANCELLED'}

        wm = context.window_manager
        wm.progress_begin(0, self._total)
        status_text_set(context, self._status_text())
        self._done = 0
        self._timer = wm.event_timer_add(0.1, window=context.window)
        wm.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        wm = context.window_manager
        if event.type == 'ESC':
            self._finish(context, cancelled=True)
            self.report({'WARNING'}, "Geo Bake Batch cancelled by user.")
            return {'CANCELLED'}

        if event.type == 'TIMER':
            if self._jobs:
                obj, mod, bake = self._jobs.pop(0)
                try:
                    with active_object(context, obj):
                        uid = obj.id_data.session_uid
                        if self.delete_only:
                            if bake_has_cache(bake):
                                bpy.ops.object.geometry_node_bake_delete_single('INVOKE_DEFAULT',
                                    session_uid=uid, modifier_name=mod.name, bake_id=bake.bake_id
                                )
                        elif self.force_rebake:
                            bpy.ops.object.geometry_node_bake_delete_single('INVOKE_DEFAULT',
                                session_uid=uid, modifier_name=mod.name, bake_id=bake.bake_id
                            )
                            bpy.ops.object.geometry_node_bake_single('INVOKE_DEFAULT',
                                session_uid=uid, modifier_name=mod.name, bake_id=bake.bake_id
                            )
                        else:
                            if not bake_has_cache(bake):
                                bpy.ops.object.geometry_node_bake_single('INVOKE_DEFAULT',
                                    session_uid=uid, modifier_name=mod.name, bake_id=bake.bake_id
                                )
                    self._done += 1
                    wm.progress_update(self._done)
                    status_text_set(context, self._status_text())
                except Exception as exc:
                    self.report({'ERROR'}, f"{obj.name}:{mod.name} - {exc}")
                    self._done += 1
                    wm.progress_update(self._done)
                    status_text_set(context, self._status_text())
            else:
                self._finish(context)
                return {'FINISHED'}

        return {'RUNNING_MODAL'}

    def _status_text(self):
        return f"Geo Bake Batch: {self._done}/{self._total}"

    def _finish(self, context, cancelled=False):
        wm = context.window_manager
        if self._timer:
            wm.event_timer_remove(self._timer)
        wm.progress_end()
        status_text_set(context, None)
        self._timer = None
        self._jobs = None


class GBB_OT_bake_missing(GBB_OT_batch_base):
    bl_idname = "gbb.bake_missing"
    bl_label = "Bake Missing"
    bl_description = "Bake all Geometry Nodes caches that are missing files."


class GBB_OT_rebake_all(GBB_OT_batch_base):
    bl_idname = "gbb.rebake_all"
    bl_label = "Rebake All"
    bl_description = "Delete and rebake every Geometry Nodes cache on the targets."
    force_rebake: BoolProperty(default=True)


class GBB_OT_clear_selected(GBB_OT_batch_base):
    bl_idname = "gbb.clear_selected"
    bl_label = "Clear Cache"
    bl_description = "Delete Geometry Nodes cache data without rebaking."
    delete_only: BoolProperty(default=True)


class GBB_PT_panel(Panel):
    bl_idname = "GBB_PT_panel"
    bl_label = "Geo Bake Batch"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Geo Bake Batch"

    def draw(self, context):
        col = self.layout.column(align=True)
        col.label(text="Selected objects:")
        row = col.row(align=True)
        op = row.operator("gbb.bake_missing", icon='REC')
        op = row.operator("gbb.rebake_all", icon='FILE_REFRESH')
        row = col.row(align=True)
        op = row.operator("gbb.clear_selected", icon='TRASH')



classes = (
    GBB_OT_bake_missing,
    GBB_OT_rebake_all,
    GBB_OT_clear_selected,
    GBB_PT_panel,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()

