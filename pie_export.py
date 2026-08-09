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
import math
import os
import re
from . import pie_material
from .shared import getTexAnimGrp, getActionCurves, \
    PIE_POLY_TEX, PIE_POLY_TEXANIM


def getCornerNormals(bm, sourceMesh, name):
    """Split normals of a triangulated bmesh, one per face corner.

    Reading them back through a temporary mesh is what makes sharp edges,
    custom normals and the Weighted Normal modifier count, none of which
    are visible in a face normal.
    """
    mesh = bpy.data.meshes.new(name)

    try:
        bm.to_mesh(mesh)

        if hasattr(mesh, 'corner_normals'):
            return [tuple(n.vector) for n in mesh.corner_normals]

        # Blender before 4.1, where split normals are opt in per mesh
        mesh.use_auto_smooth = getattr(sourceMesh, 'use_auto_smooth', True)
        mesh.auto_smooth_angle = getattr(
            sourceMesh, 'auto_smooth_angle', math.pi
        )
        mesh.calc_normals_split()
        return [tuple(loop.normal) for loop in mesh.loops]
    finally:
        bpy.data.meshes.remove(mesh)


# The game builds its index buffer with 16 bit indices, and a level which
# carries normals gets one vertex per polygon corner, so it refuses to load
# a level past this count rather than shading it wrongly.
MAX_LEVEL_POLYGONS = 8192

# The set the game and WMIT both accept in a texture page name
TEXTURE_NAME_CHARS = re.compile(r'^[A-Za-z0-9._\-]+$')


def isValidTextureName(name):
    return bool(TEXTURE_NAME_CHARS.match(name))


def hasNormalMap(root, child):
    """True when either the root or the level names a normal map."""
    if root.pie_object_prop.normal:
        return True

    for txm in list(root.pie_tex_maps) + list(child.pie_tex_maps):
        if txm.slot == 'NORMALMAP' and txm.name:
            return True

    return False


def uvIsDegenerate(uv):
    """True when the three corner UVs of a triangle have no area.

    The game cannot build a tangent frame for such a triangle and has to
    borrow one from a neighbour, so the normal map reads wrong there.
    """
    d1 = (uv[1][0] - uv[0][0], uv[1][1] - uv[0][1])
    d2 = (uv[2][0] - uv[0][0], uv[2][1] - uv[0][1])
    return d1[0] * d2[1] - d1[1] * d2[0] == 0.0


def naturalNameKey(ob):
    """Sort key for object names which compares digit runs by value.

    Blender lists children in plain alphabetical order, which would place
    "Level10" before "Level2" and permute the exported level indices.
    """
    return [int(part) if part.isdigit() else part.lower()
            for part in re.split(r'(\d+)', ob.name)]


def adjustToIntUv(num):
    result = num * 256
    while result < 0:
        result += 256
    while result > 256:
        result -= 256
    return round(result)


def getTypeNumMask(prop):
    result = 0

    if prop.adrOff:
        result += 1
    if prop.adrOn:
        result += 2
    if prop.pmr:
        result += 4
    if prop.roll:
        result += 10
    if prop.pitch:
        result += 20
    if prop.reserved:
        result += 200
    if prop.stretch:
        result += 1000
    if prop.tcMask:
        result += 10000

    return result


class Exporter():

    # a batch run wants the summary, not a line per level
    verbose = True

    def log(self, message):
        if self.verbose:
            print(message)

    def note(self, message):
        self.log('NOTE: ' + message)

    def error(self, message):
        self.log('ERROR: ' + message)
        self.errors.append(message)

    def checkTextureName(self, nameStr, slot, name):
        if not isValidTextureName(name):
            self.error(
                '{pie}: {slot} name "{name}" has characters the game cannot '
                'resolve, allowed are letters, digits, dot, underscore and '
                'hyphen'.format(pie=nameStr, slot=slot, name=name)
            )

    def warn(self, message):
        self.log('WARNING: ' + message)
        self.warnings.append(message)

    def pie_texMaps(self, ob, version, nameStr):
        """The model's texture maps, whichever fields are holding them.

        Version 2 and 3 keep them in their own properties and version 4 in
        the list, so a model whose version has been changed has them in
        the other place. The fields which suit the version win and the
        others are the fallback, so changing version carries them over
        instead of writing a model the game will not load.
        """
        obProp = ob.pie_object_prop

        legacy = [(slot, '0', name) for slot, name in (
            ('TEXTURE', obProp.texture),
            ('TCMASK', obProp.tcmaskTexture),
            ('NORMALMAP', obProp.normal),
            ('SPECULARMAP', obProp.specular),
        ) if name]

        listed = [(txm.slot, txm.tileset, txm.name)
                  for txm in ob.pie_tex_maps if txm.name]

        if version in ['2', '3']:
            maps = legacy or listed
            dropped = sorted({m[1] for m in maps if m[1] != '0'})

            if dropped:
                self.warn(
                    '{pie}: texture maps for tileset {t} are left out, '
                    'since only version 4 can hold them'
                    .format(pie=nameStr, t=', '.join(dropped))
                )

            return [m for m in maps if m[1] == '0']

        maps = listed or legacy

        # A model flagged team coloured without naming a mask leaves the
        # game to work the name out. Version 4 models do that too, so the
        # name is only written when the maps came from the older fields,
        # which means the version has been changed and this is the point
        # of writing them out in the newer form.
        upgrading = bool(legacy) and not listed

        if (upgrading and obProp.tcMask
                and not any(m[0] == 'TCMASK' for m in maps)):
            texture = next((m[2] for m in maps if m[0] == 'TEXTURE'), '')

            if texture.startswith('page-'):
                derived = pie_material.deriveTcmaskName(texture)
                index = next((ii + 1 for ii, m in enumerate(maps)
                              if m[0] == 'TEXTURE'), len(maps))
                maps.insert(index, ('TCMASK', '0', derived))
                self.note(
                    '{pie}: named the team mask {d}, which is what the game '
                    'works out from the texture'
                    .format(pie=nameStr, d=derived)
                )

        return maps

    def pie_buildNormals(self, child, bm, depsgraph, nameStr, lvl):
        """Build the NORMALS block for one triangulated level mesh.

        The game only generates tangents for a level whose normal count
        matches its polygon count, and discards the whole block otherwise
        without saying so, which is why the count is checked here.
        """
        sourceMesh = child.evaluated_get(depsgraph).data
        normals = getCornerNormals(bm, sourceMesh, nameStr + ' Normals')

        if len(normals) != len(bm.faces) * 3:
            self.warn(
                '{pie} level {num}: got {n} corner normals for {f} '
                'triangles, NORMALS not written'
                .format(pie=nameStr, num=lvl,
                        n=len(normals), f=len(bm.faces))
            )
            return ''

        self.log(
            'Exporting {pie} level {num} normals'
            .format(pie=nameStr, num=lvl)
        )

        out = ['\nNORMALS {num}'.format(num=len(bm.faces))]

        for ii in range(len(bm.faces)):
            val = []

            # corner order and axis swap both match the polygon line
            for corner in (0, 2, 1):
                n = normals[ii * 3 + corner]
                val += ['{:.6f}'.format(n[0]),
                        '{:.6f}'.format(n[2]),
                        '{:.6f}'.format(n[1])]

            out.append('\n\t' + ' '.join(val))

        return ''.join(out)

    def pie_export(self, scene, path, obs):
        self.scene = scene
        self.warnings = []
        self.errors = []

        for ob in obs:

            nameStr = ob.name if '.pie' in ob.name else ob.name + '.pie'

            pieFile = open(os.path.join(path, nameStr), 'w')

            self.log('Exporting {pie} to {path}'.format(pie=nameStr, path=path))

            ob.select_set(True)

            obProp = ob.pie_object_prop

            version = obProp.pieVersion

            pieFile.write('PIE ' + version)

            objType = getTypeNumMask(obProp)

            pieFile.write(
                '\nTYPE {num}'.format(num=objType)
            )

            pieFile.write(
                '\nINTERPOLATE {num}'.format(num=int(obProp.animInterpolate))
            )

            texMaps = self.pie_texMaps(ob, version, nameStr)

            for slot, tileset, name in texMaps:
                self.checkTextureName(nameStr, slot, name)

                if version in ['2', '3']:
                    if slot == 'TEXTURE':
                        pieFile.write('\nTEXTURE 0 {str} 0 0'.format(str=name))
                    else:
                        pieFile.write(
                            '\n{slot} 0 {str}'.format(slot=slot, str=name)
                        )
                else:
                    pieFile.write(
                        '\n{} {} {}'.format(slot, tileset, name)
                    )

            if not any(slot == 'TEXTURE' for slot, _, _ in texMaps):
                self.warn(
                    '{pie} names no texture, and the game will not load a '
                    'model without one'.format(pie=nameStr)
                )

            if obProp.event1:
                pieFile.write(
                    '\nEVENT 1 {str}'.format(str=obProp.event1)
                )

            if obProp.event2:
                pieFile.write(
                    '\nEVENT 2 {str}'.format(str=obProp.event2)
                )

            if obProp.event3:
                pieFile.write(
                    '\nEVENT 3 {str}'.format(str=obProp.event3)
                )

            if ob.children:

                lvl = 0

                def getDescendantObs(parent):
                    arr = []
                    for child in sorted(parent.children, key=naturalNameKey):
                        if (child.pie_object_prop.pieType == 'LEVEL'
                                and child.type == 'MESH'):
                            arr.append(child)
                            childDescendants = getDescendantObs(child)
                            arr.extend(childDescendants)
                    return arr

                lvlObs = getDescendantObs(ob)

                if lvlObs:
                    self.log('Exporting {pie} levels'.format(pie=nameStr))
                    pieFile.write('\nLEVELS {num}'.format(num=len(lvlObs)))

                for child in lvlObs:
                    childProp = child.pie_object_prop

                    depsgraph = bpy.context.evaluated_depsgraph_get()
                    bm = bmesh.new(use_operators=True)
                    bm.from_object(child, depsgraph)
                    bmesh.ops.triangulate(bm, faces=bm.faces)

                    lvl += 1

                    self.log(
                        'Exporting {pie} level {num}'
                        .format(pie=nameStr, num=lvl)
                    )
                    pieFile.write(
                        '\nLEVEL {num}'.format(num=lvl)
                    )

                    if version not in ['2', '3']:

                        if childProp.overrideFlags:
                            childType = getTypeNumMask(childProp)

                            pieFile.write(
                                '\nTYPE {num}'.format(num=childType)
                            )

                        if childProp.overrideInterpolate:
                            pieFile.write(
                                '\nINTERPOLATE {num}'.format(num=int(childProp.animInterpolate))
                            )

                        for txm in child.pie_tex_maps:

                            if txm.name:
                                self.checkTextureName(
                                    nameStr, txm.slot, txm.name
                                )
                                pieFile.write(
                                    '\n{} {} {}'.format(
                                        txm.slot, txm.tileset, txm.name
                                    )
                                )

                    if not bm.verts:
                        # the game expects both directives on every level,
                        # and ships placeholder models which have neither
                        # points nor polygons
                        pieFile.write('\nPOINTS 0')

                    if bm.verts:
                        self.log(
                            'Exporting {pie} level {num} points'
                            .format(pie=nameStr, num=lvl)
                        )
                        pieFile.write(
                            '\nPOINTS {num}'.format(num=len(bm.verts))
                        )

                        for vertice in bm.verts:
                            val = []

                            for num in vertice.co:
                                num = round(num / 0.01, 4)

                                if abs(num - round(num)) <= 0.000105:
                                    num = int(round(num))

                                val.append(num)

                            pieFile.write(
                                '\n\t{x} {z} {y}'
                                .format(x=val[0], y=val[1], z=val[2])
                            )

                    if bm.faces:
                        faceStr = ''
                        degenerateUvs = 0
                        self.log(
                            'Exporting {pie} level {num} polygons'
                            .format(pie=nameStr, num=lvl)
                        )

                        faceStr += '\nPOLYGONS {num}'.format(num=len(bm.faces))

                        if len(bm.faces) > MAX_LEVEL_POLYGONS:
                            self.error(
                                '{pie} level {num} has {n} polygons, and the '
                                'game refuses to load a level past {max}'
                                .format(pie=nameStr, num=lvl,
                                        n=len(bm.faces),
                                        max=MAX_LEVEL_POLYGONS)
                            )

                        if childProp.exportNormals:
                            normalStr = self.pie_buildNormals(
                                child, bm, depsgraph, nameStr, lvl
                            )
                        else:
                            normalStr = ''

                            if hasNormalMap(ob, child):
                                self.note(
                                    '{pie} level {num} has a normal map but '
                                    'writes no normals, so the game will read '
                                    'the map as object space'
                                    .format(pie=nameStr, num=lvl)
                                )

                        if len(child.pie_tex_anim_grps):
                            texAnimGrpLayer = getTexAnimGrp(bm)
                        else:
                            texAnimGrpLayer = None

                        for face in bm.faces:

                            if texAnimGrpLayer:
                                faceGrp = face[texAnimGrpLayer]
                                if faceGrp >= 0 and faceGrp < len(child.pie_tex_anim_grps):
                                    tag = child.pie_tex_anim_grps[face[texAnimGrpLayer]]
                                else:
                                    tag = None
                            else:
                                tag = None

                            uvLayer = bm.loops.layers.uv.verify()
                            uvOut = [[], [], []]

                            for ii, loop in enumerate(face.loops):
                                uvOut[ii].append(round(loop[uvLayer].uv[0], 6))
                                uvOut[ii].append(round(loop[uvLayer].uv[1], 6))

                            if uvIsDegenerate(uvOut):
                                degenerateUvs += 1

                            uvx1 = round(uvOut[0][0], 4)
                            uvy1 = round(-uvOut[0][1] + 1, 4)
                            uvx2 = round(uvOut[1][0], 4)
                            uvy2 = round(-uvOut[1][1] + 1, 4)
                            uvx3 = round(uvOut[2][0], 4)
                            uvy3 = round(-uvOut[2][1] + 1, 4)

                            if version == '2':
                                uvx1 = adjustToIntUv(uvx1)
                                uvy1 = adjustToIntUv(uvy1)
                                uvx2 = adjustToIntUv(uvx2)
                                uvy2 = adjustToIntUv(uvy2)
                                uvx3 = adjustToIntUv(uvx3)
                                uvy3 = adjustToIntUv(uvy3)

                            if tag:

                                if version == '2':
                                    tagW = adjustToIntUv(tag.imageWidth)
                                    tagH = adjustToIntUv(tag.imageHeight)
                                else:
                                    tagW = round(tag.imageWidth, 4)
                                    tagH = round(tag.imageHeight, 4)

                                faceStr += ('\n\t{type} 3 {v1} {v2} {v3} '
                                                '{tagImg} {tagRate} {tagW} '
                                                '{tagH} {uvx1} {uvy1} {uvx2} '
                                                '{uvy2} {uvx3} {uvy3}').format(
                                        type='{:x}'.format(
                                            PIE_POLY_TEX | PIE_POLY_TEXANIM
                                        ),
                                        v1=face.verts[0].index,
                                        v2=face.verts[2].index,
                                        v3=face.verts[1].index,
                                        tagImg=tag.imageCount,
                                        tagRate=tag.imageRate,
                                        tagW=tagW,
                                        tagH=tagH,
                                        uvx1=uvx1,
                                        uvy1=uvy1,
                                        uvx2=uvx3,
                                        uvy2=uvy3,
                                        uvx3=uvx2,
                                        uvy3=uvy2,
                                    )
                            else:
                                faceStr += ('\n\t{type} 3 {v1} {v2} {v3} '
                                            '{uvx1} {uvy1} {uvx2} {uvy2} '
                                            '{uvx3} {uvy3}').format(
                                    type='{:x}'.format(PIE_POLY_TEX),
                                    # Normals in Blender and in game are flipped
                                    # Import and export in opposite order to flip them
                                    v1=face.verts[0].index,
                                    v2=face.verts[2].index,
                                    v3=face.verts[1].index,
                                    uvx1=uvx1,
                                    uvy1=uvy1,
                                    uvx2=uvx3,
                                    uvy2=uvy3,
                                    uvx3=uvx2,
                                    uvy3=uvy2,
                                )

                        if degenerateUvs:
                            self.warn(
                                '{pie} level {num}: {n} triangle(s) have no '
                                'UV area, so the game cannot build a tangent '
                                'frame for them'
                                .format(pie=nameStr, num=lvl, n=degenerateUvs)
                            )

                        pieFile.write(normalStr)
                        pieFile.write(faceStr)

                    if not bm.faces:
                        pieFile.write('\nPOLYGONS 0')
                        self.note(
                            '{pie} level {num} is empty'
                            .format(pie=nameStr, num=lvl)
                        )

                    connectorObs = []
                    for connector in child.children:
                        if connector.pie_object_prop.pieType == 'CONNECTOR':
                            connectorObs.append(connector)

                    if connectorObs:
                        self.log(
                            'Exporting {pie} level {num} connectors'
                            .format(pie=nameStr, num=lvl)
                        )
                        pieFile.write(
                            '\nCONNECTORS {num}'.format(num=len(connectorObs))
                        )
                        for connector in connectorObs:

                            val = []
                            loc = connector.location

                            for num in [loc.x * 100, loc.y * 100, loc.z * 100]:
                                num = round(num, 4)

                                if abs(num - round(num)) <= 0.0001:
                                    num = int(round(num))

                                val.append(num)

                            pieFile.write(
                                '\n\t{x} {y} {z}'.format(
                                    x=val[0], y=val[1], z=val[2]
                                )
                            )

                    if ob.animation_data and ob.animation_data.action:
                        endFrame = 0
                        cName = '["{name}"]'.format(name=child.name)
                        pName = '["{name}"]'.format(
                            name=child.parent.name if child.parent else ''
                        )
                        bName = '["{name}"]'.format(name=child.parent_bone)
                        success = False
                        for fcurve in getActionCurves(ob.animation_data):

                            if (cName in fcurve.data_path or
                                    pName in fcurve.data_path or
                                    bName in fcurve.data_path):
                                success = True
                                kp = fcurve.keyframe_points
                                if kp[-1].co[0] > endFrame:
                                    endFrame = int(round(kp[-1].co[0])) + 1

                        if success:

                            restFrame = bpy.context.scene.frame_current

                            self.log(
                                'Exporting {pie} level {num} animation = True'
                                .format(pie=nameStr, num=lvl)
                            )
                            pieFile.write(
                                '\nANIMOBJECT {time} {cycles} {frames}'.format(
                                    time=childProp.animTime,
                                    cycles=childProp.animCycle,
                                    frames=endFrame
                                )
                            )

                            for ii in range(endFrame):
                                bpy.context.scene.frame_set(ii)

                                childMatrix = child.matrix_world.decompose()
                                exMatrix = child.matrix_world - ob.matrix_world

                                mLoc = exMatrix.decompose()[0]
                                mRot = childMatrix[1]
                                mRot = mRot.to_euler('YZX')
                                mScl = childMatrix[2]
                                L, r, s = [[], [], []]

                                for val in mLoc:
                                    L.append(str(round(val * 100000)))

                                for val in mRot:
                                    r.append(str(round(val * 57295.755)))

                                for val in mScl:
                                    if abs(val - round(val)) < 0.000149:
                                        s.append(str(round(val, 1)))
                                    else:
                                        s.append(str(round(val, 4)))

                                def formSpaces(num, spaces):
                                    return abs(len(num) - spaces)

                                sFr = ''.ljust(formSpaces(str(ii), 3) + 8)
                                sLX = ''.ljust(formSpaces(L[0], 8) + 4)
                                sLY = ''.ljust(formSpaces(L[1], 8))
                                sLZ = ''.ljust(formSpaces(L[2], 8))
                                sRX = ''.ljust(formSpaces(r[0], 8))
                                sRY = ''.ljust(formSpaces(r[1], 8))
                                sRZ = ''.ljust(formSpaces(r[2], 8))
                                sSX = ''.ljust(formSpaces(s[0], 8))
                                sSY = ''.ljust(formSpaces(s[1], 8))
                                sSZ = ''.ljust(formSpaces(s[2], 8))

                                pieFile.write(
                                    '\n' + sFr + str(ii) +
                                    sLX + L[0] + sLY +
                                    L[1] + sLZ + L[2] +
                                    sRX + r[0] + sRY +
                                    r[1] + sRZ + r[2] +
                                    sSX + s[0] + sSY +
                                    s[1] + sSZ + s[2]
                                )

                            bpy.context.scene.frame_set(restFrame)
                        else:
                            self.log(
                                'Exporting {pie} level {num} animation = False'
                                .format(pie=nameStr, num=lvl)
                            )
                    else:
                        self.log(
                            'Exporting {pie} level {num} animation = False'
                            .format(pie=nameStr, num=lvl)
                        )

                    exportShadow = False
                    if childProp.shadowType == 'CUSTOM':
                        for sh in child.children:
                            if sh.pie_object_prop.pieType != 'SHADOW':
                                continue
                            exportShadow = True
                            shBm = bmesh.new()
                            shBm.from_mesh(sh.evaluated_get(depsgraph).data)
                            bmesh.ops.triangulate(shBm, faces=shBm.faces)
                            break

                    # elif childProp.shadowType == 'CONVEXHULL':
                    #     exportShadow = True
                    #     shadowBm = bmesh.new()
                    #     shadowBm.from_mesh(mesh)
                    #     bmesh.ops.convex_hull(shadowBm, input=shadowBm.verts)
                    #
                    #     copyData = bpy.data.meshes.new('test')
                    #
                    #     shadowBm.to_mesh(copyData)
                    #
                    #     copy = bpy.data.objects.new('test', copyData)
                    #     bpy.context.collection.objects.link(copy)

                    if exportShadow is not False:

                        if shBm.verts:
                            self.log(
                                'Exporting {pie} level {num} shadow points'
                                .format(pie=nameStr, num=lvl)
                            )
                            pieFile.write(
                                '\nSHADOWPOINTS {num}'
                                .format(num=len(shBm.verts))
                            )

                            for vertice in shBm.verts:
                                val = []

                                for num in vertice.co:
                                    num = round(num / 0.01, 4)

                                    if abs(num - round(num)) <= 0.000105:
                                        num = int(round(num))

                                    val.append(num)

                                pieFile.write('\n\t{x} {z} {y}'.format(
                                    x=val[0], y=val[1], z=val[2])
                                )

                        if shBm.faces:
                            self.log(
                                'Exporting {pie} level {num} shadow polygons'
                                .format(pie=nameStr, num=lvl)
                            )
                            pieFile.write('\nSHADOWPOLYGONS {num}'.format(
                                num=len(shBm.faces))
                            )

                            for face in shBm.faces:
                                pieFile.write('\n\t0 3 {v1} {v2} {v3}'.format(
                                    v1=face.verts[0].index,
                                    v2=face.verts[2].index,
                                    v3=face.verts[1].index,)
                                )

                        shBm.free()

                    # if child is not lvlObs[-1]:
                    #     pieFile.write('\n')

            pieFile.close()
