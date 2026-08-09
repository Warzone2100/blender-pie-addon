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

"""Materials approximating how the game shades a .pie model.

The game's own values, for reference:

- sun direction (225, -600, 450), used as -normalize(sun)
- emissive 0, ambient 0.5, diffuse 1, specular 1
- specular shininess 0.33
"""

import bpy
import os

# Slot order is the order the game samples them in
SLOTS = ('TEXTURE', 'TCMASK', 'NORMALMAP', 'SPECULARMAP')

MATERIAL_KEY = 'pie_material_key'


# ------------------------------------------------------------- textures ---

def findTextureDir(piePath, configured):
    """Locate the directory holding a model's texture pages.

    A .pie names its textures without a path and the game resolves them
    under texpages, so the directory next to the model wins over a setting
    which may have been left over from another model set.
    """
    directory = os.path.dirname(os.path.abspath(piePath))

    while True:
        candidate = os.path.join(directory, 'texpages')

        if os.path.isdir(candidate):
            return candidate

        parent = os.path.dirname(directory)

        if parent == directory:
            break

        directory = parent

    if configured:
        configured = bpy.path.abspath(configured)

        if os.path.isdir(configured):
            return configured

    return os.path.dirname(os.path.abspath(piePath))


def loadTexture(name, texDir, slot, missing):
    """Return an image for one texture name, loading it at most once."""
    path = os.path.join(texDir, name) if texDir else name

    if os.path.isfile(path):
        image = bpy.data.images.load(path, check_existing=True)
    else:
        missing.append(name)
        image = bpy.data.images.get(name)

        if image is None:
            # keep the name and the path so that pointing Blender at the
            # right folder later is enough to fix it
            image = bpy.data.images.new(name, 8, 8)
            image.source = 'FILE'
            image.filepath = path

    if slot != 'TEXTURE':
        image.colorspace_settings.name = 'Non-Color'

    return image


def resolveTexMaps(rootMaps, levelMaps, tileset='0'):
    """Texture names for one level, with the level overriding the root."""
    maps = {}

    for name, mapTileset, slot in list(rootMaps) + list(levelMaps):
        if mapTileset != tileset or slot not in SLOTS:
            continue

        maps[slot] = name

    return maps


# ---------------------------------------------------------------- nodes ---

def newNode(tree, *idnames):
    """Add the first node type this Blender version knows about."""
    for idname in idnames:
        try:
            return tree.nodes.new(idname)
        except RuntimeError:
            continue

    raise RuntimeError('no node type available from ' + ', '.join(idnames))


def findInput(node, *names):
    """Return the first input socket present under any of these names."""
    for name in names:
        if name in node.inputs:
            return node.inputs[name]

    return None


def imageNode(tree, image, x, y):
    node = tree.nodes.new('ShaderNodeTexImage')
    node.image = image
    node.location = (x, y)
    node.label = image.name
    return node


def mathNode(tree, operation, x, y, *values):
    node = tree.nodes.new('ShaderNodeMath')
    node.operation = operation
    node.location = (x, y)

    for ii, value in enumerate(values):
        if value is not None:
            node.inputs[ii].default_value = value

    return node


def vectorMathNode(tree, operation, x, y):
    node = tree.nodes.new('ShaderNodeVectorMath')
    node.operation = operation
    node.location = (x, y)
    return node


def separateColorNode(tree, x, y):
    node = newNode(tree, 'ShaderNodeSeparateColor', 'ShaderNodeSeparateRGB')
    node.location = (x, y)
    return node


def buildNormal(tree, image, tangentSpace, x, y):
    """Return a socket carrying the surface normal in world space.

    A level with normals is read by the game through the tangent-space
    branch, and one without through the object-space branch, where the
    sampled pixel is decoded as .xzy and then yawed by 180 degrees. With
    the axis swap the geometry already uses, that comes out as red and
    green negated and blue kept.
    """
    node = imageNode(tree, image, x, y)

    if tangentSpace:
        normalMap = tree.nodes.new('ShaderNodeNormalMap')
        normalMap.location = (x + 300, y)
        tree.links.new(normalMap.inputs['Color'], node.outputs['Color'])
        return normalMap.outputs['Normal']

    separate = separateColorNode(tree, x + 300, y)
    tree.links.new(separate.inputs[0], node.outputs['Color'])

    combine = tree.nodes.new('ShaderNodeCombineXYZ')
    combine.location = (x + 660, y)

    for ii, scale in enumerate((-2.0, -2.0, 2.0)):
        decode = mathNode(tree, 'MULTIPLY_ADD', x + 480, y - ii * 160,
                          None, scale, -1.0 if scale > 0 else 1.0)
        tree.links.new(decode.inputs[0], separate.outputs[ii])
        tree.links.new(combine.inputs[ii], decode.outputs['Value'])

    transform = tree.nodes.new('ShaderNodeVectorTransform')
    transform.location = (x + 840, y)
    transform.vector_type = 'NORMAL'
    transform.convert_from = 'OBJECT'
    transform.convert_to = 'WORLD'
    tree.links.new(transform.inputs['Vector'], combine.outputs['Vector'])

    return transform.outputs['Vector']


def buildTeamMask(tree, image, teamColour, x, y):
    """Return a socket holding (teamcolour - 0.5) * mask, ready to add."""
    node = imageNode(tree, image, x, y)

    separate = separateColorNode(tree, x + 300, y)
    tree.links.new(separate.inputs[0], node.outputs['Color'])

    tint = tree.nodes.new('ShaderNodeCombineXYZ')
    tint.location = (x + 300, y - 300)

    for ii in range(3):
        tint.inputs[ii].default_value = teamColour[ii] - 0.5

    scale = vectorMathNode(tree, 'SCALE', x + 480, y - 300)
    tree.links.new(scale.inputs[0], tint.outputs['Vector'])
    tree.links.new(scale.inputs['Scale'], separate.outputs[0])

    return scale.outputs['Vector']


# ------------------------------------------------------------ materials ---

def buildPrincipled(tree, images, tangentSpace, teamColour):
    """Wire the maps into a Principled BSDF."""
    output = tree.nodes.new('ShaderNodeOutputMaterial')
    output.location = (900, 0)

    shader = tree.nodes.new('ShaderNodeBsdfPrincipled')
    shader.location = (520, 0)
    tree.links.new(output.inputs['Surface'], shader.outputs['BSDF'])

    roughness = findInput(shader, 'Roughness')

    if roughness:
        roughness.default_value = 0.4

    if 'TEXTURE' in images:
        base = imageNode(tree, images['TEXTURE'], -900, 300)
        colour = base.outputs['Color']

        if 'TCMASK' in images:
            tint = buildTeamMask(tree, images['TCMASK'], teamColour,
                                 -900, -100)
            add = vectorMathNode(tree, 'ADD', 260, 300)
            tree.links.new(add.inputs[0], colour)
            tree.links.new(add.inputs[1], tint)
            colour = add.outputs['Vector']

        tree.links.new(shader.inputs['Base Color'], colour)
        tree.links.new(shader.inputs['Alpha'], base.outputs['Alpha'])

    if 'NORMALMAP' in images:
        normal = buildNormal(tree, images['NORMALMAP'], tangentSpace,
                             -900, -500)
        tree.links.new(shader.inputs['Normal'], normal)

    if 'SPECULARMAP' in images:
        spec = imageNode(tree, images['SPECULARMAP'], -900, -900)
        separate = separateColorNode(tree, -600, -900)
        tree.links.new(separate.inputs[0], spec.outputs['Color'])

        level = findInput(shader, 'Specular IOR Level', 'Specular')

        if level:
            tree.links.new(level, separate.outputs[0])


def getMaterial(maps, texDir, tangentSpace, teamColour, missing):
    """Return a material for one texture set, building it if needed.

    Materials are shared between every level and every model which uses
    the same maps on the same shading path.
    """
    key = '|'.join(['1' if tangentSpace else '0']
                   + [maps.get(slot, '') for slot in SLOTS])

    for material in bpy.data.materials:
        if material.get(MATERIAL_KEY) == key:
            return material

    images = {}

    for slot in SLOTS:
        if slot in maps:
            images[slot] = loadTexture(maps[slot], texDir, slot, missing)

    name = os.path.splitext(maps.get('TEXTURE', 'PIE Material'))[0]

    if not tangentSpace and 'NORMALMAP' in maps:
        name += ' object space'

    material = bpy.data.materials.new(name)
    material[MATERIAL_KEY] = key
    material.use_nodes = True
    material.node_tree.nodes.clear()

    buildPrincipled(material.node_tree, images, tangentSpace, teamColour)

    if hasattr(material, 'blend_method'):
        material.blend_method = 'HASHED'

    return material
