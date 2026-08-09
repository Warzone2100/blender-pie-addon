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

"""Building the object hierarchy a .pie model needs.

A mesh on its own has geometry and nothing else. A .pie model is a root
object carrying the model's settings, with one level per mesh, each
parented to a bone so that an animation has somewhere to live. Meshes
brought in from another format have to be given that structure before they
can be exported.
"""

import bpy
import os

from .shared import e_TexMapSlot

SLOT_INDEX = {slot[0]: ii for ii, slot in enumerate(e_TexMapSlot)}


def applyObjectTransform(ob):
    """Bake an object's transform into its mesh, and say whether it did.

    A level's placement in a .pie is its geometry, so the exporter writes
    vertex coordinates in the mesh's own space and never looks at the
    object transform. A mesh which arrives moved or rotated would lose
    that silently.
    """
    matrix = ob.matrix_world.copy()

    if matrix == matrix.Identity(4):
        return False

    ob.data.transform(matrix)

    # a mirrored transform reverses which side of a face is the front
    if matrix.to_3x3().determinant() < 0.0:
        ob.data.flip_normals()

    ob.matrix_world = matrix.Identity(4)
    return True


def findImage(socket):
    """Follow a shader input back to the image feeding it."""
    seen = 0

    while socket is not None and socket.is_linked and seen < 8:
        node = socket.links[0].from_node
        seen += 1

        if node.type == 'TEX_IMAGE':
            return node.image

        socket = next((inp for inp in node.inputs if inp.is_linked), None)

    return None


def texMapsFromMaterial(material):
    """Texture names held in a material's nodes, by .pie slot.

    An .obj keeps its maps in a .mtl, which Blender turns into image
    nodes, so the names can be read back out of the node tree.
    """
    maps = {}

    if material is None or not material.use_nodes:
        return maps

    shader = next((node for node in material.node_tree.nodes
                   if node.type == 'BSDF_PRINCIPLED'), None)

    if shader is None:
        return maps

    wanted = (
        ('TEXTURE', ('Base Color',)),
        ('NORMALMAP', ('Normal',)),
        ('SPECULARMAP', ('Specular IOR Level', 'Specular')),
    )

    for slot, names in wanted:
        for name in names:
            if name not in shader.inputs:
                continue

            image = findImage(shader.inputs[name])

            if image is None:
                continue

            maps[slot] = os.path.basename(image.filepath) or image.name
            break

    return maps


def setTexMaps(ob, maps):
    """Fill in a root object's texture map list."""
    for slot, name in sorted(maps.items(), key=lambda x: SLOT_INDEX[x[0]]):
        texMap = ob.pie_tex_maps.add()
        texMap.name = name
        texMap['slot'] = SLOT_INDEX[slot]
        texMap['tileset'] = 0

    ob.pie_tex_maps_index = len(ob.pie_tex_maps) - 1


def makePieModel(context, name, meshObs, version='4', applyTransforms=True,
                 readMaterials=True, extraTexMaps=None, exportNormals=True):
    """Wrap meshes as a .pie model and return the new root object.

    Levels are numbered in the order given. Anything the source format
    cannot describe, such as connectors, events and the model flags, is
    left at its default for the artist to fill in.

    Pass exportNormals as None to take that setting from each mesh, which
    is what a file holding its own normals should do. A mesh built in
    Blender has none to read, so the default is to write them.
    """
    # rename the meshes first, or the root collides with a mesh already
    # holding the model's name and the exported file is named after the
    # collision instead
    for ii, ob in enumerate(meshObs, start=1):
        ob.name = '{n} Level{ii}'.format(n=name, ii=ii)
        ob.data.name = ob.name

    armature = bpy.data.armatures.new(name)
    root = bpy.data.objects.new(name, armature)
    context.collection.objects.link(root)

    root.pie_object_prop.pieType = 'ROOT'
    root.pie_object_prop.pieVersion = version
    root.show_in_front = True

    maps = {}
    perLevel = []

    for ii, ob in enumerate(meshObs, start=1):
        if applyTransforms:
            applyObjectTransform(ob)

        levelMaps = {}

        if readMaterials and ob.data.materials:
            levelMaps = texMapsFromMaterial(ob.data.materials[0])

        if not maps:
            maps = dict(levelMaps)

        perLevel.append((ob, levelMaps))

        levelName = ob.name

        context.view_layer.objects.active = root
        bpy.ops.object.mode_set(mode='EDIT', toggle=False)

        bone = root.data.edit_bones.new(levelName)
        bone.head = (0, 0, 0)
        bone.tail = (0, 0.125, 0)
        boneName = bone.name

        bpy.ops.object.mode_set(mode='OBJECT', toggle=False)
        root.data.bones[boneName].use_relative_parent = True

        ob.parent = root
        ob.parent_type = 'BONE'
        ob.parent_bone = boneName
        ob.pie_object_prop.pieType = 'LEVEL'

        ob.pie_object_prop.exportNormals = (
            bool(ob.data.has_custom_normals) if exportNormals is None
            else exportNormals
        )

    if extraTexMaps:
        maps.update(extraTexMaps)

    if maps:
        setTexMaps(root, maps)

    # a level whose material names a different map overrides the root for
    # that slot, which is what the format allows from version 4 on
    for ob, levelMaps in perLevel:
        setTexMaps(ob, {slot: name for slot, name in levelMaps.items()
                        if maps.get(slot) != name})

    context.view_layer.objects.active = root
    return root
