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
import math
from . import pie_material
from .shared import getTexAnimGrp, bindActionSlot, actionIsShared, \
    naturalNameKey, PIE_POLY_TEX, PIE_POLY_TEXANIM, PIE_POLY_KNOWN


def convertStrListToFloatList(ls):
    return [float(word) for word in ls]

def convertStrListToIntList(ls):
    return [int(word) for word in ls]

def convertPolygonList(ls):
    """The flags are hexadecimal, the next 4 are int,
    following elements are actually floats
    """
    flags = int(ls[0], 16)

    # the flags decide how long the line is: a textured polygon carries 6
    # texture coordinates, and an animated one 4 animation values before
    # them, so reading it against the wrong length silently shifts the
    # coordinates rather than failing
    expected = 5

    if flags & PIE_POLY_TEX:
        expected += 6

    if flags & PIE_POLY_TEXANIM:
        expected += 4

    if len(ls) < expected:
        raise ValueError(
            'polygon with flags {f:x} needs {e} values, found {g}'.format(
                f=flags, e=expected, g=len(ls)
            )
        )

    out = [flags] + [int(word) for word in ls[1:5]]
    for i in range(5, len(ls)):
        out.append(float(ls[i]))
    return out

def convertAnimTransformList(ls):
    """First 7 elements are int, final 3 are floats"""
    out = [int(word) for word in ls[:7]]
    out += [float(word) for word in ls[7:]]
    return out

def newTexAnimGroup(ob, poly, intUV):
    ob.pie_tex_anim_grps.add()
    ob.pie_tex_anim_grps_index = len(ob.pie_tex_anim_grps) - 1
    grpII = ob.pie_tex_anim_grps_index
    grpName = 'Texture Animation Group {n}'.format(n=grpII + 1)

    ob.pie_tex_anim_grps[grpII].name = grpName
    ob.pie_tex_anim_grps[grpII].imageCount = int(poly[5])
    ob.pie_tex_anim_grps[grpII].imageRate = int(poly[6])

    if intUV:
        ob.pie_tex_anim_grps[grpII].imageWidth = float(poly[7] / 256)
        ob.pie_tex_anim_grps[grpII].imageHeight = float(poly[8] / 256)
    else:
        ob.pie_tex_anim_grps[grpII].imageWidth = float(poly[7])
        ob.pie_tex_anim_grps[grpII].imageHeight = float(poly[8])


def makeConnector(collection, levelOb, index, location):
    """Add one connector to a level, named the way an import names them.

    The order matters: the game reaches connectors by index and what each
    one means is fixed, so connector 1 of a chassis is the ground turret
    mount and connector 2 the one for VTOL weapons.
    """
    connectorOb = bpy.data.objects.new(
        '{name} Connector{num}'.format(name=levelOb.name, num=index), None
    )
    connectorOb.empty_display_size = 0.125
    connectorOb.empty_display_type = 'ARROWS'
    connectorOb.location = location
    connectorOb.parent = levelOb
    connectorOb.pie_object_prop.pieType = 'CONNECTOR'

    collection.objects.link(connectorOb)

    return connectorOb


def getConnectors(levelOb):
    """A level's connectors, in the order they are written out."""
    return [ob for ob in sorted(levelOb.children, key=naturalNameKey)
            if ob.pie_object_prop.pieType == 'CONNECTOR']


class ImportOptions():
    """Settings for one import.

    Held apart from the scene so that a script can drive an import without
    building a scene first, and so that resetting the scene between files
    does not reset them.
    """

    def __init__(self, createMaterials=True, texDirs=(),
                 shadingModel='PRINCIPLED', teamColour=(0.0, 1.0, 0.0)):
        self.createMaterials = createMaterials
        self.texDirs = list(texDirs)
        self.shadingModel = shadingModel
        self.teamColour = teamColour

    @classmethod
    def fromScene(cls, scene):
        prop = scene.pie_import_prop
        return cls(prop.createMaterials,
                   [d.path for d in prop.texDirs if d.path],
                   prop.shadingModel, tuple(prop.teamColour))


class Importer():

    tex_map_ordered = []

    headers = [
        'PIE', 'TYPE', 'INTERPOLATE', 'TEXTURE', 'NORMALMAP', 'SPECULARMAP', 'TCMASK', 'EVENT',
        'LEVELS', 'LEVEL', 'POINTS', 'NORMALS', 'POLYGONS', 'CONNECTORS',
        'ANIMOBJECT', 'SHADOWPOINTS', 'SHADOWPOLYGONS',
        # deprecated and ignored by the game, listed here so that they end
        # the preceding block instead of being read as data for it
        'MATERIALS', 'SHADERS',
    ]

    def pie_parse(self, pieFile):
        with open(pieFile, 'r') as pie:
            return self.pie_read(pie, os.path.basename(pieFile))

    def pie_read(self, pie, pieName):

        self.polygonFlags = set()

        pie_info = {
            'PIE': 0,
            'TYPE': 0,
            'INTERPOLATE': 0,
            'TEXMAPS': [],
            'EVENT': [],
            'LEVELS': [],
        }

        lvl = -1
        reading = ''

        for lineNum, line in enumerate(pie, start=1):

            # a comment can start anywhere on the line, and the part before
            # it can be blank or contain nothing but whitespace
            ls = line.split('#')[0].split()

            if not ls:
                continue

            fl = ls[0]

            try:
                if fl in self.headers:
                    reading = fl

                    if fl in ['PIE', 'TYPE', 'INTERPOLATE']:

                        if lvl < 0:
                            pie_info[fl] = int(ls[1])
                        else:
                            pie_info['LEVELS'][lvl][reading] = int(ls[1])

                    elif fl in ['TEXTURE', 'TCMASK', 'NORMALMAP', 'SPECULARMAP']:
                        tileset = ls[1]
                        texname = ls[2]

                        if lvl < 0:
                            pie_info['TEXMAPS'].append((texname, tileset, fl))
                        else:
                            pie_info['LEVELS'][lvl]['TEXMAPS'].append((texname, tileset, fl))

                    elif fl == 'EVENT':
                        pie_info[fl].append([ls[1], ls[2]])

                    elif fl == 'LEVEL':
                        pie_info['LEVELS'].append({
                            'TYPE': None,
                            'INTERPOLATE': None,
                            'TEXMAPS': [],
                            'POINTS': [],
                            'NORMALS': [],
                            'POLYGONS': [],
                            'CONNECTORS': [],
                            'ANIMOBJECT': [],
                            'SHADOWPOINTS': [],
                            'SHADOWPOLYGONS': [],
                        })
                        lvl += 1

                    elif fl == 'ANIMOBJECT':
                        pie_info['LEVELS'][lvl][fl].append(
                            ([int(ls[1]), int(ls[2])])
                        )

                else:

                    result = None

                    if reading in ['POINTS', 'SHADOWPOINTS', 'CONNECTORS']:
                        li = convertStrListToFloatList(ls)

                        if reading == 'CONNECTORS':
                            result = (li[0] * 0.01, li[1] * 0.01, li[2] * 0.01)
                        else:
                            result = (li[0] * 0.01, li[2] * 0.01, li[1] * 0.01)

                    elif reading == 'POLYGONS':
                        result = tuple(convertPolygonList(ls))
                        self.polygonFlags.add(result[0])

                        # from_pydata accepts an index past the end of the
                        # points and builds a broken mesh out of it, where
                        # the game refuses the file
                        points = len(pie_info['LEVELS'][lvl]['POINTS'])

                        for index in result[2:5]:
                            if index < 0 or index >= points:
                                raise ValueError(
                                    'point index {i} in a level with {n} '
                                    'points'.format(i=index, n=points)
                                )

                    elif reading == 'ANIMOBJECT':
                        result = tuple(convertAnimTransformList(ls))

                    elif reading == 'NORMALS':
                        result = tuple(convertStrListToFloatList(ls))

                    elif reading == 'SHADOWPOLYGONS':
                        result = tuple(convertStrListToIntList(ls))

                    if result is not None:
                        pie_info['LEVELS'][lvl][reading].append(result)
            except (IndexError, KeyError, ValueError) as err:
                raise ValueError(
                    '{f}, line {n}: {e}'.format(
                        f=pieName, n=lineNum, e=err
                    )
                ) from err

        return pie_info

    def pie_buildMaterial(self, pieParse, level, meshOb, tangentSpace, root):
        """Attach a material built from the level's texture maps."""
        maps = pie_material.resolveTexMaps(
            pieParse['TEXMAPS'], level['TEXMAPS']
        )

        if not maps:
            return

        # a model which is flagged team coloured without naming a mask
        # leaves the game to work the name out, so do the same rather than
        # previewing it without its team colour
        if 'TCMASK' not in maps and 'TEXTURE' in maps:
            if root.pie_object_prop.tcMask:
                maps['TCMASK'] = pie_material.deriveTcmaskName(
                    maps['TEXTURE']
                )

        material = pie_material.getMaterial(
            maps, self.texDirs, tangentSpace, self.shadingModel,
            self.teamColour, self.missing
        )

        meshOb.data.materials.append(material)

    def pie_generateBlenderObjects(self, pieParse, pieName):
        armature = bpy.data.armatures.new(pieName)
        armatureObject = bpy.data.objects.new(pieName, armature)
        bpy.context.collection.objects.link(armatureObject)

        armatureObject.pie_object_prop.pieType = 'ROOT'
        armatureObject.show_in_front = True

        self.pie_loadProperties(pieParse, armatureObject)

        currentLvl = 0

        for action in list(bpy.data.actions):
            if action.name != pieName + ' Anim':
                continue

            # from Blender 4.4 an action can hold animation for several
            # objects, and removing it takes all of them with it
            if actionIsShared(action, armatureObject):
                self.warnings.append(
                    '{n} is animated by an action which something else '
                    'uses, so a new one was made rather than replacing it'
                    .format(n=pieName)
                )
                continue

            bpy.data.actions.remove(action)

        for level in pieParse['LEVELS']:
            currentLvl += 1

            nameStr = '{n} Level{ii}'.format(n=pieName, ii=currentLvl)

            bpy.context.view_layer.objects.active = armatureObject
            bpy.ops.object.mode_set(mode='EDIT', toggle=False)

            bone = armatureObject.data.edit_bones.new(nameStr)
            bone.head = (0, 0, 0)
            bone.tail = (0, 0.125, 0)

            boneName = bone.name

            bpy.ops.object.mode_set(mode='OBJECT', toggle=False)

            armatureObject.data.bones[boneName].use_relative_parent = True

            mesh = bpy.data.meshes.new(nameStr)
            mesh.uv_layers.new()

            meshOb = bpy.data.objects.new(nameStr, mesh)
            meshOb.parent = armatureObject
            meshOb.parent_type = 'BONE'
            meshOb.parent_bone = nameStr
            bpy.context.collection.objects.link(meshOb)

            meshOb.pie_object_prop.pieType = 'LEVEL'
            self.pie_loadProperties(level, meshOb)

            bpy.context.view_layer.objects.active = meshOb

            # * POINTS/POLYGONS * #

            pie_points = level['POINTS']
            pie_polygons = []

            for p in level['POLYGONS']:
                # Normals in Blender and in game are flipped
                # Import and export in opposite order to flip them
                pie_polygons.append((p[2], p[4], p[3]))
            mesh.from_pydata(pie_points, [], pie_polygons)

            animatedPolygons = []
            for ii, p in enumerate(level['POLYGONS']):
                L = ii * 3

                uvData = meshOb.data.uv_layers.active.data

                # m is for modifying the index taken as UV data
                # depending on if the PIE polygon is animated.
                m = 0
                if p[0] & PIE_POLY_TEXANIM:
                    animatedPolygons.append(ii)
                    m = 4

                if pieParse['PIE'] == 2:
                    uvData[L + 0].uv = ((p[5 + m] / 256, (-p[6 + m] / 256) + 1))
                    uvData[L + 1].uv = ((p[9 + m] / 256, (-p[10 + m] / 256) + 1))
                    uvData[L + 2].uv = ((p[7 + m] / 256, (-p[8 + m] / 256) + 1))
                else:
                    uvData[L + 0].uv = ((p[5 + m], -p[6 + m] + 1))
                    uvData[L + 1].uv = ((p[9 + m], -p[10 + m] + 1))
                    uvData[L + 2].uv = ((p[7 + m], -p[8 + m] + 1))

            bpy.ops.object.mode_set(mode='EDIT', toggle=False)
            bm = bmesh.from_edit_mesh(mesh)
            faces = bm.faces

            for ii in animatedPolygons:
                p = level['POLYGONS'][ii]
                texAnimGrpLayer = getTexAnimGrp(bm)

                if meshOb.pie_tex_anim_grps is None:
                    newTexAnimGroup(meshOb, p, pieParse['PIE'] == 2)
                    faces.ensure_lookup_table()
                    faces[ii][texAnimGrpLayer] = 0
                else:
                    success = False
                    for jj, tag in enumerate(meshOb.pie_tex_anim_grps):

                        if pieParse['PIE'] == 2:
                            tagIsEqual = (
                                p[5] == tag.imageCount and
                                p[6] == tag.imageRate and
                                math.isclose(p[7] / 256, tag.imageWidth, abs_tol=0.00005) and
                                math.isclose(p[8] / 256, tag.imageHeight, abs_tol=0.00005)
                            )
                        else:
                            tagIsEqual = (
                                p[5] == tag.imageCount and
                                p[6] == tag.imageRate and
                                math.isclose(p[7], tag.imageWidth, abs_tol=0.00005) and
                                math.isclose(p[8], tag.imageHeight, abs_tol=0.00005)
                            )

                        if tagIsEqual:
                            faces[ii][texAnimGrpLayer] = jj
                            success = True
                            break

                    if success is False:
                        newTexAnimGroup(meshOb, p, pieParse['PIE'] == 2)
                        faces.ensure_lookup_table()
                        faces[ii][texAnimGrpLayer] = len(meshOb.pie_tex_anim_grps) - 1

            bpy.ops.object.mode_set(mode='OBJECT', toggle=False)

            # * NORMALS * #

            hasNormals = self.pie_loadNormals(mesh, level)
            meshOb.pie_object_prop.exportNormals = hasNormals

            # * MATERIAL * #

            if self.createMaterials:
                self.pie_buildMaterial(pieParse, level, meshOb, hasNormals,
                                       armatureObject)

            # * SHADOW POINTS/POLYGONS * #

            if level['SHADOWPOINTS'] and level['SHADOWPOLYGONS']:

                meshOb.pie_object_prop.shadowType = 'CUSTOM'

                shMesh = bpy.data.meshes.new(nameStr + ' Shadow')
                shMeshOb = bpy.data.objects.new(nameStr + ' Shadow', shMesh)
                shMeshOb.parent = meshOb

                shMeshOb.pie_object_prop.pieType = 'SHADOW'

                bpy.context.collection.objects.link(shMeshOb)

                sh_points = level['SHADOWPOINTS']
                sh_polygons = []

                for p in level['SHADOWPOLYGONS']:
                    # same winding reversal as the level polygons above
                    sh_polygons.append((p[2], p[4], p[3]))

                shMesh.from_pydata(sh_points, [], sh_polygons)

            # * CONNECTORS * #

            for ii, connector in enumerate(level['CONNECTORS'], start=1):
                makeConnector(
                    bpy.context.collection, meshOb, ii, connector
                )

            # * ANIMOBJECT * #

            bpy.context.view_layer.objects.active = armatureObject
            bpy.ops.object.mode_set(mode='POSE', toggle=False)

            poseBone = armatureObject.pose.bones[boneName]

            if level['ANIMOBJECT']:

                if armatureObject.animation_data is None:
                    armatureObject.animation_data_create()
                    action = bpy.data.actions.new(pieName + ' Anim')

                armatureObject.animation_data.action = action

                lAP = 'pose.bones["{n}"].location'.format(n=nameStr)
                rAP = 'pose.bones["{n}"].rotation_euler'.format(n=nameStr)
                sAP = 'pose.bones["{n}"].scale'.format(n=nameStr)

                lXCrv = action.fcurves.new(lAP, index=0, action_group=nameStr)
                lYCrv = action.fcurves.new(lAP, index=1, action_group=nameStr)
                lZCrv = action.fcurves.new(lAP, index=2, action_group=nameStr)
                rXCrv = action.fcurves.new(rAP, index=0, action_group=nameStr)
                rYCrv = action.fcurves.new(rAP, index=1, action_group=nameStr)
                rZCrv = action.fcurves.new(rAP, index=2, action_group=nameStr)
                sXCrv = action.fcurves.new(sAP, index=0, action_group=nameStr)
                sYCrv = action.fcurves.new(sAP, index=1, action_group=nameStr)
                sZCrv = action.fcurves.new(sAP, index=2, action_group=nameStr)

                if len(level['ANIMOBJECT']) > 1:
                    self.scene.frame_start = level['ANIMOBJECT'][1][0]

                for key in level['ANIMOBJECT']:
                    if len(key) < 10:
                        meshOb.pie_object_prop.animTime = key[0]
                        meshOb.pie_object_prop.animCycle = key[1]
                        continue

                    lXCrv.keyframe_points.insert(key[0], key[1] * 0.00001)
                    lYCrv.keyframe_points.insert(key[0], key[2] * 0.00001)
                    lZCrv.keyframe_points.insert(key[0], key[3] * 0.00001)
                    rXCrv.keyframe_points.insert(key[0], key[4] * 0.0000174533)
                    rYCrv.keyframe_points.insert(key[0], key[5] * 0.0000174533)
                    rZCrv.keyframe_points.insert(key[0], key[6] * 0.0000174533)
                    sXCrv.keyframe_points.insert(key[0], key[7])
                    sYCrv.keyframe_points.insert(key[0], key[8])
                    sZCrv.keyframe_points.insert(key[0], key[9])

                    if self.scene.frame_end < key[0]:
                        self.scene.frame_end = key[0]

            armatureObject.select_set(True)
            bpy.context.view_layer.objects.active = armatureObject

            poseBone.rotation_mode = 'XYZ'

            bpy.ops.object.mode_set(mode='OBJECT', toggle=False)

        # the slot only exists once the action holds a curve, so this can
        # only happen after every level has been read
        if armatureObject.animation_data is not None:
            bindActionSlot(armatureObject.animation_data, pieName)

    def pie_loadNormals(self, mesh, level):
        """Apply a level's NORMALS block as Blender custom split normals.

        The block holds one normal per polygon corner, so it carries the
        artist's smoothing exactly. Corners are matched by vertex index
        rather than by position in the loop, because the winding was
        reversed when the polygon was built.

        Returns True when a usable block was found and applied.
        """
        normals = level['NORMALS']

        if not normals or len(normals) != len(mesh.polygons):
            return False

        loopNormals = [(0.0, 0.0, 1.0)] * len(mesh.loops)

        for ii, poly in enumerate(mesh.polygons):
            row = normals[ii]
            pieVerts = level['POLYGONS'][ii][2:5]
            byVert = {}

            for corner in range(3):
                n = row[corner * 3:corner * 3 + 3]
                # same axis swap as the points
                byVert[pieVerts[corner]] = (n[0], n[2], n[1])

            for li in poly.loop_indices:
                loopNormals[li] = byVert.get(
                    mesh.loops[li].vertex_index, tuple(poly.normal)
                )

        for poly in mesh.polygons:
            poly.use_smooth = True

        if hasattr(mesh, 'use_auto_smooth'):    # Blender before 4.1
            mesh.use_auto_smooth = True

        mesh.normals_split_custom_set(loopNormals)

        return True

    def pie_loadTexMaps(self, pieParse, pieObject):

        if pieParse.get('PIE', 0) in [2, 3]:
            # only run this part of the code for a root object with version 2 or 3
            objProp = pieObject.pie_object_prop
            for pie_tex_map in pieParse['TEXMAPS']:

                if pie_tex_map[2] == 'TEXTURE':
                    objProp.texture = pie_tex_map[0]

                elif pie_tex_map[2] == 'TCMASK':
                    objProp.tcmaskTexture = pie_tex_map[0]

                elif pie_tex_map[2] == 'NORMALMAP':
                    objProp.normal = pie_tex_map[0]

                elif pie_tex_map[2] == 'SPECULARMAP':
                    objProp.specular = pie_tex_map[0]

        else:
            if len(pieParse['TEXMAPS']):
                for pie_tex_map in pieParse['TEXMAPS']:
                    tex_map = pieObject.pie_tex_maps.add()
                    tex_map.name, tex_map.tileset, tex_map.slot = pie_tex_map

    def pie_loadProperties(self, pieParse, pieObject):

        def getMaskArray(pieType, len):
            flagsStr = str(bin(int(str(pieType), 16)))[2:][::-1].ljust(len, '0')
            return [int(ii) for ii in flagsStr]

        objProp = pieObject.pie_object_prop

        if pieParse.get('PIE', None) != None:
            objProp.pieVersion = str(pieParse['PIE'])

        if pieParse.get('EVENT', None) != None:
            for event in pieParse['EVENT']:
                if event[0] == '1':
                    objProp.event1 = event[1]
                elif event[0] == '2':
                    objProp.event2 = event[1]
                elif event[0] == '3':
                    objProp.event3 = event[1]

        if pieParse.get('TYPE', None) != None:
            flags = getMaskArray(pieParse['TYPE'], 17)

            if objProp.pieType == 'LEVEL':
                objProp.overrideFlags = True

            objProp.adrOff = flags[0]
            objProp.adrOn = flags[1]
            objProp.pmr = flags[2]
            objProp.roll = flags[4]
            objProp.pitch = flags[5]
            objProp.reserved = flags[9]
            objProp.stretch = flags[12]
            objProp.tcMask = flags[16]

        if pieParse.get('INTERPOLATE', None) != None:

            if objProp.pieType == 'LEVEL':
                objProp.overrideInterpolate = True

            objProp.animInterpolate = bool(pieParse['INTERPOLATE'])

        self.pie_loadTexMaps(pieParse, pieObject)

    def pie_run_import(self, scene, piePath, pieName, options=None):
        self.scene = scene
        self.missing = []
        self.warnings = []

        if options is None:
            options = ImportOptions.fromScene(scene)

        self.createMaterials = options.createMaterials
        self.shadingModel = options.shadingModel
        self.teamColour = tuple(options.teamColour)
        self.texDirs = pie_material.findTextureDirs(piePath, options.texDirs)

        pieParse = self.pie_parse(piePath)

        unknown = sorted(f for f in self.polygonFlags if f & ~PIE_POLY_KNOWN)

        if unknown:
            self.warnings.append(
                '{f}: polygon flags {v} carry bits the format does not '
                'define, and only the textured and animated ones are kept'
                .format(f=pieName,
                        v=', '.join('{:x}'.format(u) for u in unknown))
            )

        try:
            self.pie_generateBlenderObjects(pieParse, pieName)
        finally:
            # object generation switches modes several times, so a failure
            # part way through can leave the scene in edit or pose mode
            if bpy.context.mode != 'OBJECT' and bpy.context.object:
                try:
                    bpy.ops.object.mode_set(mode='OBJECT', toggle=False)
                except RuntimeError:
                    pass

    def pie_import_quick(self, scene, pieDir, pieMesh, options=None):
        self.pie_run_import(
            scene, os.path.join(pieDir, pieMesh), pieMesh, options
        )

    def pie_import(self, scene, pieDir, options=None):
        self.pie_run_import(
            scene, pieDir, os.path.splitext(os.path.basename(pieDir))[0],
            options
        )
