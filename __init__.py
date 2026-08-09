#!/usr/bin/python3
# -*- coding: utf-8 -*- #

# ##### BEGIN GPL LICENSE BLOCK #####
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software Foundation,
#  Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA.
#
# ##### END GPL LICENSE BLOCK #####

import bpy
import bmesh
import os
import traceback
from . import pie_export
from . import pie_import
from . import pie_material
from . import pie_model
from .shared import *
from bpy.types import Scene, Object
from bpy.props import \
    BoolProperty as BoolProp, \
    PointerProperty as PointerProp, \
    IntProperty as IntProp, \
    FloatProperty as FloatProp, \
    FloatVectorProperty as FloatVectorProp, \
    EnumProperty as EnumProp, \
    StringProperty as StrProp, \
    CollectionProperty as ColProp


bl_info = {
    'name': 'pie_addon for .pie format: used by Warzone 2100',
    'author': 'John Wharton',
    'version': (1, 2, 0),
    'blender': (2, 90, 0),
    'description': 'Allows Blender to import/export models in the .pie format',
    'category': 'Import-Export',
}

DESC_TEXPROP_NAME = f'''The given file name for the texture'''
DESC_TEXPROP_SLOT = f'''Determines which slot the texture fills in the shader'''
DESC_TEXPROP_TILESET = f'''Specifies which tileset this texture should be used for'''

DESC_ROOT_EVENT1 = f'''Active animation event'''
DESC_ROOT_EVENT2 = f'''Firing animation event'''
DESC_ROOT_EVENT3 = f'''Death animation event'''
DESC_ROOT_INTERPOLATE = f'''Toggles sub-keyframe interpolation for the anim object(s) of the Root or Level'''

DESC_LEV_ANIMTIME = f'''Amount of time each animation cycles takes to complete'''
DESC_LEV_ANIMCYCLE = f'''Number of times an animation will repeat.\n"0" indicates that the animation will loop indefinitely'''
DESC_LEV_EXPNORNMAL = f'''Writes a NORMALS block holding the mesh's split normals.\nThe game needs one to shade the level with tangent space normal maps rather than object space ones'''

DESC_MAKE_NAME = f'''Name for the new model, which is also the exported file name'''
DESC_MAKE_TRANSFORMS = f'''Bakes each object's transform into its mesh.\nA level's placement in the file is its geometry, so a transform which is left on the object is not exported'''
DESC_MAKE_MATERIALS = f'''Reads texture names out of the first material, which is how a model brought in from another format keeps its maps'''

DESC_CONN_FILEPATH = f'''The .pie file to take connectors from'''
DESC_CONN_REPLACE = f'''Replaces the connectors a level already has.\nWithout this a level which already has some is left alone, since the order they are in is what gives each one its meaning'''

DESC_IMPORT_FILEPATH = f'''File path used for importing a .pie file'''
DESC_IMPORT_MATERIALS = f'''Builds a material from the model's texture maps so that it is not imported untextured'''
DESC_IMPORT_TEXDIR = f'''Extra folders to look in for texture pages, searched in this order.\nA "texpages" folder at or above the model is searched after these, so a model set which has one needs nothing here'''
DESC_IMPORT_SHADING = f'''How closely the material should follow the game's own lighting'''
DESC_IMPORT_TEAM = f'''Team colour used to preview the TCMask.\nChanging it affects materials built afterwards'''
DESC_EXPORT_DIRECTORY = f'''File directory used for exporting .pie files'''


def texMapSlotPropGet(self):
    try:
        return self['slot']
    except KeyError:
        self['slot'] = 0
        return self['slot']


def texMapSlotPropSet(self, val):
    for txm in self.id_data.pie_tex_maps:
        if self.as_pointer() == txm.as_pointer():
            continue

        if e_TexMapSlot[val][0] == txm.slot and self.tileset == txm.tileset:
            return

    self['slot'] = val


def texMapTilesetPropGet(self):
    try:
        return self['tileset']
    except KeyError:
        self['tileset'] = 0
        return self['tileset']


def texMapTilesetPropSet(self, val):
    for txm in self.id_data.pie_tex_maps:
        if self.as_pointer() == txm.as_pointer():
            continue

        if self.slot == txm.slot and val == int(txm.tileset):
            return

    self['tileset'] = val


class PIE_TexDirProps(bpy.types.PropertyGroup):
    path: StrProp(
        options=set(), name='Path', description=DESC_IMPORT_TEXDIR,
        default='', subtype='DIR_PATH'
    )


class PIE_TexDirList(bpy.types.UIList):
    bl_idname = 'UI_UL_PIE_TexDir'

    def draw_item(self, context, layout, data, item, icon, active_data,
                  active_propname, index, flt_flag):
        if self.layout_type in {'DEFAULT', 'COMPACT'}:
            layout.prop(item, 'path', text='', emboss=False,
                        icon_value=icon)


class PIE_TexDirOperationAdd(bpy.types.Operator):
    bl_idname = 'pie.tex_dir_add'
    bl_label = 'Add texture directory'
    bl_options = {'REGISTER', 'UNDO'}
    bl_description = 'Adds a folder to look in for texture pages'

    def execute(self, context):
        field = context.scene.pie_import_prop
        field.texDirs.add()
        field.texDirs_index = len(field.texDirs) - 1

        return {'FINISHED'}


class PIE_TexDirOperationRemove(bpy.types.Operator):
    bl_idname = 'pie.tex_dir_remove'
    bl_label = 'Remove texture directory'
    bl_options = {'REGISTER', 'UNDO'}
    bl_description = 'Removes the selected folder'

    def execute(self, context):
        field = context.scene.pie_import_prop
        field.texDirs.remove(field.texDirs_index)

        if field.texDirs_index == len(field.texDirs):
            field.texDirs_index -= 1

        return {'FINISHED'}


class PIE_TexDirOperationMove(bpy.types.Operator):
    bl_idname = 'pie.tex_dir_move'
    bl_label = 'Move texture directory'
    bl_options = {'REGISTER', 'UNDO'}
    bl_description = 'Moves the selected folder, which changes the order '\
                     'the folders are searched in'

    shift: IntProp(name='shift', default=0)

    def execute(self, context):
        field = context.scene.pie_import_prop
        index = field.texDirs_index
        shifted = index + self.shift

        if 0 <= shifted < len(field.texDirs):
            field.texDirs.move(index, shifted)
            field.texDirs_index = shifted

        return {'FINISHED'}


class PIE_TexMapProps(bpy.types.PropertyGroup):
    name: StrProp(
        options=set(), name='Name', description=DESC_TEXPROP_NAME
    )
    slot: EnumProp(
        options=set(), name='Slot', description=DESC_TEXPROP_SLOT,
        get=texMapSlotPropGet, set=texMapSlotPropSet,
        items=e_TexMapSlot,
    )
    tileset: EnumProp(
        options=set(), name='Tileset', description=DESC_TEXPROP_TILESET,
        get=texMapTilesetPropGet, set=texMapTilesetPropSet,
        items=e_TexMapTileset,
    )


class PIE_TexMapList(bpy.types.UIList):
    bl_idname = 'UI_UL_PIE_TexMap'

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index, flt_flag):
        if self.layout_type in {'DEFAULT', 'COMPACT'}:
            row = layout.row()
            split = row.split()
            split.ui_units_x = 3.5
            split.prop(item, 'slot', text='', emboss=False)
            split = row.split()
            split.ui_units_x = 4.0
            split.prop(item, 'tileset', text='', emboss=False)
            row.prop(item, 'name', text='', emboss=False, icon_value=icon)


class PIE_TexMapPanel(bpy.types.Panel):
    bl_idname = 'OBJECT_PT_PIE_TexMap'
    bl_label = 'PIE Texture Maps'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'object'
    bl_mode = 'edit'
    bl_parent_id = 'OBJECT_PT_PIE_ObjectPanel'

    @classmethod
    def poll(cls, context):
        ob = context.object
        root_ob = findPieRootObject(ob)
        return ob and (ob == root_ob or (
            root_ob is not None and
            root_ob.pie_object_prop.pieVersion == '4' and
            ob.pie_object_prop.pieType == 'LEVEL' and
            ob.type == "MESH"
        ))

    def draw(self, context):
        layout = self.layout
        ob = context.object
        length = len(ob.pie_tex_maps)

        root_ob = findPieRootObject(ob)
        if int(root_ob.pie_object_prop.pieVersion) < 4:
            layout.label(icon="INFO", text="NOTE: This is for defining texture maps only in PIE 4")

        rows = 2
        if length > 1:
            rows = 4

        row = layout.row()
        col = row.column()
        col.template_list(
            'UI_UL_PIE_TexMap', 'pie_tex_maps', ob, 'pie_tex_maps',
            ob, 'pie_tex_maps_index', rows=rows
        )
        col = row.column(align=True)
        col.operator('pie.tex_map_add', icon='ADD', text='')

        if length > 0:
            col.operator('pie.tex_map_remove', icon='REMOVE', text='')
        if length > 1:
            s = 'pie.tex_map_move'
            col.separator()
            col.operator(s, icon='TRIA_UP', text='').shift = -1
            col.operator(s, icon='TRIA_DOWN', text='').shift = 1


class PIE_TexMapOperationAdd(bpy.types.Operator):
    bl_idname = 'pie.tex_map_add'
    bl_label = 'Add texture animation group'
    bl_description = 'Adds a texture animation group for the .pie model'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        ob = context.object
        unusedSlot = getPieUnusedTexMapSlot(ob)

        if unusedSlot is not None:
            texMap = ob.pie_tex_maps.add()
            texMap.name = 'texture_name.png'
            texMap['slot'], texMap['tileset'] = unusedSlot

        ob.pie_tex_maps_index = len(ob.pie_tex_maps) - 1

        return {'FINISHED'}


class PIE_TexMapOperationRemove(bpy.types.Operator):
    bl_idname = 'pie.tex_map_remove'
    bl_label = 'Remove texture animation group'
    bl_description = 'Removes the active texture animation group'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        ob = context.object
        mapIndex = ob.pie_tex_maps_index

        ob.pie_tex_maps.remove(mapIndex)

        if ob.pie_tex_maps_index == len(ob.pie_tex_maps):
            ob.pie_tex_maps_index = ob.pie_tex_maps_index - 1

        return {'FINISHED'}


class PIE_TexMapOperationMove(bpy.types.Operator):
    bl_idname = 'pie.tex_map_move'
    bl_label = 'Move texture animation group'
    bl_description = 'Moves the active texture animation group'

    shift: IntProp(name='shift', default=0)
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        ob = context.object
        ii = ob.pie_tex_maps_index
        iiShift = ii + self.shift

        if iiShift < len(ob.pie_tex_maps) and iiShift >= 0:
            ob.pie_tex_maps.move(ii, iiShift)
            ob.pie_tex_maps_index += self.shift

        return {'FINISHED'}


class PIE_TexAnimGrpOptions(bpy.types.PropertyGroup):
    name: StrProp(
        name='name', default='Texture Animation Group'
    )
    imageCount: IntProp(
        options=set(), min=0
    )
    imageRate: IntProp(
        options=set(), min=0, default=1
    )
    imageWidth: FloatProp(
        options=set(), min=0.0, max=1.0, default=1.0, subtype='FACTOR'
    )
    imageHeight: FloatProp(
        options=set(), min=0.0, max=1.0, default=1.0, subtype='FACTOR'
    )


class PIE_TexAnimGrpPanel(bpy.types.Panel):
    bl_idname = 'OBJECT_PT_PIE_TexAnimGrp'
    bl_label = 'PIE Texture Animation Groups'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'object'
    bl_mode = 'edit'
    bl_parent_id = 'OBJECT_PT_PIE_ObjectPanel'

    @classmethod
    def poll(cls, context):
        ob = context.object
        return ob and (
            ob.pie_object_prop.pieType == 'LEVEL' and
            ob.type == "MESH"
        )

    def draw(self, context):
        layout = self.layout
        ob = context.object

        if context.object.type == 'MESH':

            length = len(ob.pie_tex_anim_grps)

            rows = 2
            if length > 1:
                rows = 4

            row = layout.row()
            col = row.column()
            col.template_list(
                'UI_UL_list', 'pie_tex_anim_grps', ob, 'pie_tex_anim_grps',
                ob, 'pie_tex_anim_grps_index', rows=rows
            )
            col = row.column(align=True)
            col.operator('pie.tex_anim_grp_add', icon='ADD', text='')

            if length > 0:
                col.operator('pie.tex_anim_grp_remove', icon='REMOVE', text='')
            if length > 1:
                s = 'pie.tex_anim_grp_move'
                col.separator()
                col.operator(s, icon='TRIA_UP', text='').shift = -1
                col.operator(s, icon='TRIA_DOWN', text='').shift = 1

            texAnimGrpIndex = ob.pie_tex_anim_grps_index

            if texAnimGrpIndex >= 0 and texAnimGrpIndex < length:
                texAnimGrp = ob.pie_tex_anim_grps[texAnimGrpIndex]

                layout.use_property_split = True

                row = layout.row()
                row.operator('pie.tex_anim_grp_set', text='Set')
                row.operator('pie.tex_anim_grp_select', text='Select')
                layout.separator()

                layout.prop(texAnimGrp, 'imageCount', text='Images')
                layout.prop(texAnimGrp, 'imageRate', text='Rate')
                main = layout.row(align=True)
                main.use_property_split = False
                split = main.split(factor=0.4, align=True)
                row = split.row(align=True)
                row.alignment = 'RIGHT'
                row.label(text='Width/Height')
                row = split.row(align=True)
                row.prop(texAnimGrp, 'imageWidth', text='')
                row.prop(texAnimGrp, 'imageHeight', text='')
                main.separator(factor=3.5)


class PIE_TexAnimGrpOperationAdd(bpy.types.Operator):
    bl_idname = 'pie.tex_anim_grp_add'
    bl_label = 'Add texture animation group'
    bl_description = 'Adds a texture animation group for the .pie model'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        ob = context.object
        name = 'Texture Animation Group ' + str(len(ob.pie_tex_anim_grps))

        texAnimGrp = ob.pie_tex_anim_grps.add()
        texAnimGrp.name = name

        ob.pie_tex_anim_grps_index = len(ob.pie_tex_anim_grps) - 1

        return {'FINISHED'}


class PIE_TexAnimGrpOperationRemove(bpy.types.Operator):
    bl_idname = 'pie.tex_anim_grp_remove'
    bl_label = 'Remove texture animation group'
    bl_description = 'Removes the active texture animation group'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        ob = context.object
        obMode = ob.mode == 'OBJECT'
        bpy.ops.object.mode_set(mode='EDIT', toggle=False)
        bm = bmesh.from_edit_mesh(ob.data)
        tagLayer = getTexAnimGrp(bm)
        grpIndex = ob.pie_tex_anim_grps_index

        for face in bm.faces:
            val = face[tagLayer]
            if val == grpIndex:
                face[tagLayer] = -1
            elif val > grpIndex:
                face[tagLayer] = val - 1

        ob.pie_tex_anim_grps.remove(grpIndex)

        if ob.pie_tex_anim_grps_index == len(ob.pie_tex_anim_grps):
            ob.pie_tex_anim_grps_index = ob.pie_tex_anim_grps_index - 1

        if obMode:
            bpy.ops.object.mode_set(mode='OBJECT', toggle=False)

        return {'FINISHED'}


class PIE_TexAnimGrpOperationMove(bpy.types.Operator):
    bl_idname = 'pie.tex_anim_grp_move'
    bl_label = 'Move texture animation group'
    bl_description = 'Moves the active texture animation group'

    shift: IntProp(name='shift', default=0)
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        ob = context.object
        grpIndex = ob.pie_tex_anim_grps_index
        grpIndexShift = grpIndex + self.shift

        if grpIndexShift < len(ob.pie_tex_anim_grps) and grpIndexShift >= 0:
            obMode = ob.mode == 'OBJECT'
            bpy.ops.object.mode_set(mode='EDIT', toggle=False)
            bm = bmesh.from_edit_mesh(ob.data)
            tagLayer = getTexAnimGrp(bm)

            ob.pie_tex_anim_grps.move(grpIndex, grpIndexShift)

            for face in bm.faces:
                val = face[tagLayer]
                if val == grpIndex:
                    face[tagLayer] = grpIndexShift
                elif val == grpIndexShift:
                    face[tagLayer] = grpIndex

            ob.pie_tex_anim_grps_index += self.shift

            if obMode:
                bpy.ops.object.mode_set(mode='OBJECT', toggle=False)

        return {'FINISHED'}


class PIE_TexAnimGrpOperationSelect(bpy.types.Operator):
    bl_idname = 'pie.tex_anim_grp_select'
    bl_label = 'Select texture animation group'
    bl_description = 'Selects faces assigned to the texture animation group'

    @classmethod
    def poll(cls, context):
        return context.object and context.object.mode == 'EDIT'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        ob = context.object
        bm = bmesh.from_edit_mesh(ob.data)
        tagLayer = getTexAnimGrp(bm)

        for face in bm.faces:
            face.select = True if face[tagLayer] == ob.pie_tex_anim_grps_index else False

        bmesh.update_edit_mesh(ob.data)

        return {'FINISHED'}


class PIE_TexAnimGrpOperationSet(bpy.types.Operator):
    bl_idname = 'pie.tex_anim_grp_set'
    bl_label = 'Set texture animation group'
    bl_description = 'Sets the texture animation group to the selected faces'

    @classmethod
    def poll(cls, context):
        return context.object and context.object.mode == 'EDIT'

    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        ob = context.object
        bm = bmesh.from_edit_mesh(ob.data)
        tagLayer = getTexAnimGrp(bm)

        for face in bm.faces:
            if face.select:
                face[tagLayer] = ob.pie_tex_anim_grps_index

        return {'FINISHED'}


class PIE_ObjectPanel(bpy.types.Panel):
    bl_idname = 'OBJECT_PT_PIE_ObjectPanel'
    bl_label = 'PIE Object'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'object'

    def draw(self, context):
        layout = self.layout

        field = context.object.pie_object_prop

        layout.prop(field, 'pieType', text='PIE Object Type')

        if field.pieType == 'NONE' and context.object.type == 'MESH':
            layout.operator('pie.make_model')

        if field.pieType == 'ROOT':
            layout.operator('pie.import_connectors')
            layout.prop(field, 'pieVersion', text='PIE Version')
            layout.prop(field, 'event1', text='Event 1')
            layout.prop(field, 'event2', text='Event 2')
            layout.prop(field, 'event3', text='Event 3')
            layout.separator()
            self.ui_draw_flag_props(context, layout.box())
            layout.prop(field, "animInterpolate")
            if field.pieVersion in ['2', '3']:
                layout.prop(field, 'texture', text='Texture map')
                layout.prop(field, 'tcmaskTexture', text='Team mask map')
                layout.prop(field, 'normal', text='Normal map')
                layout.prop(field, 'specular', text='Specular map')

        elif field.pieType == 'LEVEL':
            layout.prop(field, 'shadowType', text='Shadow Type')

            pieRootOb = findPieRootObject(context.object)
            if pieRootOb and pieRootOb.pie_object_prop.pieVersion == '4':
                layout.prop(field, 'overrideFlags', text='Level Override Flags')

                if field.overrideFlags:
                    self.ui_draw_flag_props(context, layout.box())

                layout.prop(field, 'overrideInterpolate')

                if field.overrideInterpolate:
                    layout.prop(field, "animInterpolate")

            layout.separator()
            layout.use_property_split = True
            layout.prop(field, 'exportNormals', text='Export vertex normals')
            layout.prop(field, 'animTime', text='Animation Time')
            layout.prop(field, 'animCycle', text='Animation Cycles')

    def ui_draw_flag_props(self, context, layout):
        field = context.object.pie_object_prop
        col = layout.column_flow(columns=2)

        col.prop(field, 'adrOff', text='Additive rendering off')
        col.prop(field, 'adrOn', text='Additive rendering on')
        col.prop(field, 'pmr', text='Premultiplied rendering')
        col.prop(field, 'roll', text='Roll to face camera')
        col.prop(field, 'pitch', text='Pitch to face camera')
        col.prop(field, 'reserved', text='Reserved (Compatibility)')
        col.prop(field, 'stretch', text='Do not stretch to terrain')
        col.prop(field, 'tcMask', text='Team Colored')


class PIE_MakeModelOperation(bpy.types.Operator):
    """Build a PIE root and levels around the selected meshes"""
    bl_idname = 'pie.make_model'
    bl_label = 'Make PIE model from selected meshes'
    bl_options = {'REGISTER', 'UNDO'}

    name: StrProp(name='Name', description=DESC_MAKE_NAME, default='')
    applyTransforms: BoolProp(
        name='Apply Transforms', description=DESC_MAKE_TRANSFORMS,
        default=True
    )
    readMaterials: BoolProp(
        name='Read Texture Names', description=DESC_MAKE_MATERIALS,
        default=True
    )

    @classmethod
    def poll(cls, context):
        return any(ob.type == 'MESH' for ob in context.selected_objects)

    def invoke(self, context, event):
        if not self.name:
            active = context.object
            self.name = active.name if active else 'model'

        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        meshObs = sorted(
            (ob for ob in context.selected_objects if ob.type == 'MESH'),
            key=pie_export.naturalNameKey
        )

        if not meshObs:
            self.report({'ERROR'}, 'Select at least one mesh')
            return {'CANCELLED'}

        for ob in meshObs:
            if ob.pie_object_prop.pieType != 'NONE':
                self.report(
                    {'ERROR'},
                    '{n} is already part of a PIE model'.format(n=ob.name)
                )
                return {'CANCELLED'}

        pie_model.makePieModel(
            context, self.name or 'model', meshObs,
            applyTransforms=self.applyTransforms,
            readMaterials=self.readMaterials
        )

        return {'FINISHED'}


class PIE_ImportConnectorsOperation(bpy.types.Operator):
    """Take the connectors of another .pie into this model"""
    bl_idname = 'pie.import_connectors'
    bl_label = 'Import connectors from a .pie'
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = '.pie'
    filter_glob: StrProp(default='*.pie', options={'HIDDEN'})
    filepath: StrProp(
        name='File Path', description=DESC_CONN_FILEPATH, maxlen=1023,
        default='', subtype='FILE_PATH'
    )
    replace: BoolProp(
        name='Replace Existing', description=DESC_CONN_REPLACE, default=True
    )

    @classmethod
    def poll(cls, context):
        return (context.object is not None
                and findPieRootObject(context.object) is not None)

    def execute(self, context):
        root = findPieRootObject(context.object)

        if root is None:
            self.report({'ERROR'}, 'Select an object in a PIE model first')
            return {'CANCELLED'}

        try:
            source = importer.pie_parse(self.filepath)
        except Exception as err:                            # noqa: BLE001
            traceback.print_exc()
            self.report({'ERROR'}, describeError('read', err))
            return {'CANCELLED'}

        levels = getLevelObjects(root)
        sourceLevels = source['LEVELS']
        added = 0
        kept = 0
        beyond = 0

        for index, level in enumerate(sourceLevels):
            if not level['CONNECTORS']:
                continue

            if index >= len(levels):
                # a level this model does not have, so there is nowhere
                # for its connectors to go
                beyond += 1
                continue

            levelOb = levels[index]
            existing = pie_import.getConnectors(levelOb)

            if existing and not self.replace:
                kept += 1
                continue

            for ob in existing:
                bpy.data.objects.remove(ob, do_unlink=True)

            for number, location in enumerate(level['CONNECTORS'], start=1):
                pie_import.makeConnector(
                    context.collection, levelOb, number, location
                )
                added += 1

        if beyond:
            self.report(
                {'WARNING'},
                '{n} level(s) of the source have no counterpart here, so '
                'their connectors were left out'.format(n=beyond)
            )

        if kept:
            self.report(
                {'INFO'},
                '{n} level(s) already had connectors and were left '
                'alone'.format(n=kept)
            )

        self.report({'INFO'}, '{n} connector(s) added'.format(n=added))

        return {'FINISHED'}

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)

        return {'RUNNING_MODAL'}


class PIE_ObjectOptions(bpy.types.PropertyGroup):
    pieType: EnumProp(options=set(), items=e_ObjectPieType, default='NONE')

    pieVersion: EnumProp(options=set(), items=e_PieVersion, default='4')
    shadowType: EnumProp(
        options=set(), items=e_ObjectPieShadowType, default='DEFAULT'
    )
    event1: StrProp(options=set(), description=DESC_ROOT_EVENT1)
    event2: StrProp(options=set(), description=DESC_ROOT_EVENT2)
    event3: StrProp(options=set(), description=DESC_ROOT_EVENT3)

    overrideFlags: BoolProp(options=set(), default=False)
    adrOff: BoolProp(options=set())
    adrOn: BoolProp(options=set())
    pmr: BoolProp(options=set())
    roll: BoolProp(options=set())
    pitch: BoolProp(options=set())
    reserved: BoolProp(options=set(), default=True)
    stretch: BoolProp(options=set())
    tcMask: BoolProp(options=set())
    texture: StrProp(options=set())
    tcmaskTexture: StrProp(options=set())
    normal: StrProp(options=set())
    specular: StrProp(options=set())

    exportNormals: BoolProp(
        options=set(), name='exportNormals',
        description=DESC_LEV_EXPNORNMAL, default=True
    )
    overrideInterpolate: BoolProp(
        options=set(), name="Level Override Interpolate", default=False
    )
    animInterpolate: BoolProp(
        options=set(), name='Interpolate Animation', description=DESC_ROOT_INTERPOLATE, default=True
    )
    animTime: IntProp(
        options=set(), name='animTime', description=DESC_LEV_ANIMTIME
    )
    animCycle: IntProp(
        options=set(), name='animCycle', description=DESC_LEV_ANIMCYCLE
    )


exporter = pie_export.Exporter()


class PIE_ExportPanel(bpy.types.Panel):
    bl_idname = 'OBJECT_PT_PIE_ExportPanel'
    bl_label = 'PIE Export'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'scene'

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        layout.prop(scene.pie_export_prop, 'rootDir', text='Directory')
        layout.operator('pie.export_quick', text='Export selected .pie models')


class PIE_ExportOptions(bpy.types.PropertyGroup):
    rootDir: StrProp(name='Root Directory', default='', subtype='DIR_PATH')


class PIE_ExportOperationQuick(bpy.types.Operator):
    bl_idname = 'pie.export_quick'
    bl_label = 'Export .pie'
    bl_options = {'UNDO'}

    # execute rather than invoke, so that a script can call this and the
    # button still reaches it through Blender's default invoke
    def execute(self, context):
        scene = context.scene
        rootDir = bpy.path.abspath(scene.pie_export_prop.rootDir)

        if not rootDir:
            self.report({'ERROR'}, 'Set an export directory first')
            return {'CANCELLED'}

        if not os.path.isdir(rootDir):
            self.report(
                {'ERROR'}, 'Not a directory: {d}'.format(d=rootDir)
            )
            return {'CANCELLED'}

        obs = []

        for ob in bpy.context.selected_objects:
            pieType = ob.pie_object_prop.pieType
            while ob.parent is not None and pieType != "ROOT":
                ob = ob.parent
            if ob.pie_object_prop.pieType == "ROOT":
                if ob not in obs:
                    obs.append(ob)
                    ob.select_set(False)

        if len(obs) == 0:
            self.report(
                {'ERROR'}, (
                    'You must select at least 1 "Root" PIE object or an '
                    'object which is parented to one before exporting'
                )
            )
        else:
            try:
                exporter.pie_export(scene, rootDir, obs)
            except Exception as err:                        # noqa: BLE001
                traceback.print_exc()
                self.report({'ERROR'}, describeError('export', err))
                return {'CANCELLED'}

            for message in exporter.warnings:
                self.report({'WARNING'}, message)

            for message in exporter.errors:
                self.report({'ERROR'}, message)

        return {'FINISHED'}


class PIE_ExportOperation(bpy.types.Operator):
    """Export a .pie file"""
    bl_idname = 'pie.export'
    bl_label = 'Export .pie to directory'
    bl_options = {'UNDO'}

    filename_ext = '.pie'
    filter_glob: StrProp(default='*.pie', options={'HIDDEN'})
    directory: StrProp(
        name='File Directory',
        description=DESC_EXPORT_DIRECTORY,
        maxlen=1023,
        default=''
    )

    def execute(self, context):
        scene = context.scene

        obs = []

        for ob in bpy.context.selected_objects:
            pieType = ob.pie_object_prop.pieType
            while ob.parent is not None and pieType != "ROOT":
                ob = ob.parent
            if ob.pie_object_prop.pieType == "ROOT":
                if ob not in obs:
                    obs.append(ob)
                    ob.select_set(False)

        if len(obs) == 0:
            self.report(
                {'ERROR'}, (
                    'You must select at least 1 "Root" PIE object or an '
                    'object which is parented to one before exporting'
                )
            )
        else:
            try:
                exporter.pie_export(scene, self.properties.directory, obs)
            except Exception as err:                        # noqa: BLE001
                traceback.print_exc()
                self.report({'ERROR'}, describeError('export', err))
                return {'CANCELLED'}

            for message in exporter.warnings:
                self.report({'WARNING'}, message)

            for message in exporter.errors:
                self.report({'ERROR'}, message)

        return {'FINISHED'}

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)

        return {'RUNNING_MODAL'}


importer = pie_import.Importer()


def describeError(action, err):
    """What failed, and for an unexpected failure what kind it was.

    A bad file raises OSError or ValueError and its message says enough. A
    different type means the add-on itself went wrong, which is worth
    saying rather than presenting as a problem with the model.
    """
    if isinstance(err, (OSError, ValueError)):
        return 'Could not {a}: {e}'.format(a=action, e=err)

    return 'Could not {a}: {t}: {e}'.format(
        a=action, t=type(err).__name__, e=err
    )


def reportMissingTextures(operator, importer):
    if not importer.missing:
        return

    operator.report(
        {'WARNING'},
        'Texture(s) not found in {d}: {n}'.format(
            d=', '.join(importer.texDirs),
            n=', '.join(sorted(set(importer.missing)))
        )
    )


class PIE_ImportPanel(bpy.types.Panel):
    bl_idname = 'OBJECT_PT_PIE_ImportPanel'
    bl_label = 'PIE Import'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'scene'

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        field = scene.pie_import_prop

        layout.prop(field, 'pieFile', text='.pie File')
        layout.prop(field, 'rootDir', text='Directory')
        layout.operator('pie.import_quick', text='Import .pie Model')

        layout.separator()
        layout.prop(field, 'createMaterials')

        if field.createMaterials:
            box = layout.box()
            box.label(text='Texture Directories')
            row = box.row()
            col = row.column()
            col.template_list(
                'UI_UL_PIE_TexDir', 'texDirs', field, 'texDirs',
                field, 'texDirs_index', rows=2
            )
            col = row.column(align=True)
            col.operator('pie.tex_dir_add', icon='ADD', text='')

            if len(field.texDirs):
                col.operator('pie.tex_dir_remove', icon='REMOVE', text='')

            if len(field.texDirs) > 1:
                col.separator()
                col.operator('pie.tex_dir_move',
                             icon='TRIA_UP', text='').shift = -1
                col.operator('pie.tex_dir_move',
                             icon='TRIA_DOWN', text='').shift = 1

            box.prop(field, 'shadingModel')
            box.prop(field, 'teamColour')

            if field.shadingModel == 'PRINCIPLED':
                box.label(
                    icon='INFO',
                    text='Preview only: the game does not use Principled'
                )


class PIE_ImportOptions(bpy.types.PropertyGroup):
    pieFile: StrProp(name='pieFile', default='')
    rootDir: StrProp(name='rootDir', default='', subtype='DIR_PATH')
    createMaterials: BoolProp(
        options=set(), name='Create Materials',
        description=DESC_IMPORT_MATERIALS, default=True
    )
    texDirs: ColProp(type=PIE_TexDirProps)
    texDirs_index: IntProp(default=-1)
    shadingModel: EnumProp(
        options=set(), name='Shading', description=DESC_IMPORT_SHADING,
        items=e_ShadingModel, default='PRINCIPLED'
    )
    teamColour: FloatVectorProp(
        options=set(), name='Team Colour', description=DESC_IMPORT_TEAM,
        subtype='COLOR', size=3, min=0.0, max=1.0, default=(0.0, 1.0, 0.0)
    )


class PIE_ImportOperationQuick(bpy.types.Operator):
    bl_idname = 'pie.import_quick'
    bl_label = 'Import .pie'
    bl_options = {'UNDO'}

    # execute rather than invoke, so that a script can call this and the
    # button still reaches it through Blender's default invoke
    def execute(self, context):
        scene = context.scene
        fileName = scene.pie_import_prop.pieFile
        rootDir = scene.pie_import_prop.rootDir

        for ob in bpy.data.objects:
            if fileName != ob.name:
                continue
            self.report(
                {'ERROR'}, (
                    'There is already an object which matches the filename '
                    + fileName
                )
            )
            return {'FINISHED'}

        try:
            importer.pie_import_quick(scene, rootDir, fileName)
        except Exception as err:                            # noqa: BLE001
            # the console keeps the stack, the user gets the message
            traceback.print_exc()
            self.report({'ERROR'}, describeError('import', err))
            return {'CANCELLED'}

        reportMissingTextures(self, importer)

        for message in importer.warnings:
            self.report({'WARNING'}, message)

        return {'FINISHED'}


class PIE_ImportOperation(bpy.types.Operator):
    """Import a .pie file"""
    bl_idname = 'pie.import'
    bl_label = 'Import .pie'
    bl_options = {'UNDO'}

    filename_ext = '.pie'
    filter_glob: StrProp(default='*.pie', options={'HIDDEN'})

    filepath: StrProp(
        name='File Path',
        description=DESC_IMPORT_FILEPATH,
        maxlen=1023,
        default=''
    )

    def execute(self, context):

        try:
            importer.pie_import(context.scene, self.properties.filepath)
        except Exception as err:                            # noqa: BLE001
            # the console keeps the stack, the user gets the message
            traceback.print_exc()
            self.report({'ERROR'}, describeError('import', err))
            return {'CANCELLED'}

        reportMissingTextures(self, importer)

        for message in importer.warnings:
            self.report({'WARNING'}, message)

        return {'FINISHED'}

    def invoke(self, context, event):

        context.window_manager.fileselect_add(self)

        return {'RUNNING_MODAL'}


classes = (
    PIE_ImportConnectorsOperation,
    PIE_TexDirProps,
    PIE_TexDirList,
    PIE_TexDirOperationAdd,
    PIE_TexDirOperationRemove,
    PIE_TexDirOperationMove,
    PIE_MakeModelOperation,
    PIE_ExportOperation,
    PIE_ExportOperationQuick,
    PIE_ExportOptions,
    PIE_ExportPanel,
    PIE_ImportOperation,
    PIE_ImportOperationQuick,
    PIE_ImportOptions,
    PIE_ImportPanel,
    PIE_ObjectOptions,
    PIE_ObjectPanel,
    PIE_TexMapProps,
    PIE_TexMapList,
    PIE_TexMapOperationAdd,
    PIE_TexMapOperationRemove,
    PIE_TexMapOperationMove,
    PIE_TexMapPanel,
    PIE_TexAnimGrpOptions,
    PIE_TexAnimGrpOperationAdd,
    PIE_TexAnimGrpOperationRemove,
    PIE_TexAnimGrpOperationMove,
    PIE_TexAnimGrpOperationSelect,
    PIE_TexAnimGrpOperationSet,
    PIE_TexAnimGrpPanel,
)


def menu_pie_import(self, context):
    self.layout.operator('pie.import', text='Warzone 2100 Model (.pie)')


def menu_pie_export(self, context):
    self.layout.operator('pie.export', text='Warzone 2100 Model (.pie)')


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    Scene.pie_export_prop = PointerProp(type=PIE_ExportOptions)
    Scene.pie_import_prop = PointerProp(type=PIE_ImportOptions)
    Object.pie_object_prop = PointerProp(type=PIE_ObjectOptions)
    Object.pie_tex_maps = ColProp(type=PIE_TexMapProps)
    Object.pie_tex_maps_index = IntProp(default=-1)
    Object.pie_tex_anim_grps = ColProp(type=PIE_TexAnimGrpOptions)
    Object.pie_tex_anim_grps_index = IntProp(default=-1)
    bpy.types.TOPBAR_MT_file_export.append(menu_pie_export)
    bpy.types.TOPBAR_MT_file_import.append(menu_pie_import)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    bpy.types.TOPBAR_MT_file_export.remove(menu_pie_export)
    bpy.types.TOPBAR_MT_file_import.remove(menu_pie_import)


if __name__ == '__main__':
    register()
