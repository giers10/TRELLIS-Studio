"""Supply the image tool with a single consistent orthographic reference atlas."""


def prompt(brief, prop=False):
    subject = brief.strip()
    if not subject:
        raise ValueError("Describe the subject first.")
    pose = (
        "Show the same stable object in a useful neutral configuration. Preserve the orientation of its functional front and all moving parts. Keep the base level."
        if prop
        else "Use a neutral rigging pose. On a biped use an A-pose with arms 35–45 degrees away from the torso, separate hands and hips, feet slightly apart. On a quadruped use a natural standing pose with clear gaps between legs. Keep appendages visible. Avoid loose accessories or held objects unless essential."
    )
    return f"""Create a single square 2 by 2 orthographic turnaround atlas for 3D reconstruction.
Depict {subject}
Use any supplied subject image as the design reference. Preserve exact identity, silhouette, markings, materials and colors, including which side each asymmetric detail belongs to. Infer unseen surfaces consistently.
Four equal square quadrants, one complete view centered in each quadrant at the same scale, occupying about 82% of its cell with transparent space on every edge. Use a truly transparent background. No grid, dividers, shadows on the ground, labels, text, watermarks or extra objects.
At top left, show the front facing the viewer.
At top right, show a strict profile from the camera at the viewer's left, front of the subject pointing toward the RIGHT edge of the page.
At bottom left, show the straight rear view, facing directly away.
At bottom right, show the opposite profile, front pointing toward the LEFT edge of the page.
Keep the camera level, exact quarter-turn increments, no perspective or three-quarter angles. Rotate the same subject rigidly, remaining in one pose. {pose}
Readable surface colors, even diffuse studio light, crisp silhouettes and consistent scale. Show all extremities and preserve the same proportions and details in all four views."""
