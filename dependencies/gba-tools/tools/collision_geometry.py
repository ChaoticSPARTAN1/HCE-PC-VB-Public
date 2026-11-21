"""Preserve the representable parts of source collision faces at Q8 limits.

Clipping changes a triangle's boundary, never its plane, winding or surface
flags. It creates no faces along the clipping box. Original in-range triangles
stay first and in order so an existing collision cook can retain their IDs.
"""
import math


def clip_polygon(poly, limit):
    for axis in range(3):
        for sign in (1, -1):
            result=[]
            for index,a in enumerate(poly):
                b=poly[(index+1)%len(poly)]
                da,db=limit-sign*a[axis],limit-sign*b[axis]
                if da>=0:result.append(a)
                if (da>=0)!=(db>=0):
                    fraction=da/(da-db)
                    point=tuple(x+(y-x)*fraction for x,y in zip(a,b))
                    # Exact boundary avoids float noise just outside the box.
                    point=point[:axis]+(sign*limit,)+point[axis+1:]
                    result.append(point)
            poly=result
            if len(poly)<3:return []
    return poly


def clip_triangles(triangles, limit):
    if not math.isfinite(limit) or not 0<limit<128:raise ValueError('Invalid Q8 collision range')
    kept=[];appended=[]
    report=dict(source_triangles=len(triangles),retained_triangles=0,crossing_triangles=0,
                wholly_outside_triangles=0,clipped_triangles=0,quantized_degenerate_triangles=0,
                quantized_winding_unstable_triangles=0,
                plane_error_max=0.0,limit=limit)
    for triangle in triangles:
        points=triangle['p']
        if all(abs(value)<=limit for point in points for value in point):
            kept.append(triangle);continue
        poly=clip_polygon(list(points),limit)
        if len(poly)<3:
            report['wholly_outside_triangles']+=1;continue
        report['crossing_triangles']+=1
        normal=triangle['n'];origin=points[0]
        for point in poly:
            error=abs(sum(n*(v-o) for n,v,o in zip(normal,point,origin)))
            report['plane_error_max']=max(report['plane_error_max'],error)
            if error>1e-6:raise ValueError('Clipped collision vertex left its source plane')
        for index in range(1,len(poly)-1):
            face=(poly[0],poly[index],poly[index+1])
            q=[tuple(round(value*256) for value in point) for point in face]
            a=[q[1][k]-q[0][k] for k in range(3)];b=[q[2][k]-q[0][k] for k in range(3)]
            cross=(a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
            if not any(cross):
                report['quantized_degenerate_triangles']+=1;continue
            if sum(x*n for x,n in zip(cross,normal))<=0:
                # A very thin source sliver can reverse after vertex rounding.
                # Keep no inverted artificial collider for a sub-Q8 boundary.
                report['quantized_winding_unstable_triangles']+=1;continue
            appended.append(dict(triangle,p=face,plane_d8=round(sum(n*v for n,v in zip(normal,origin))*256)))
    report.update(retained_triangles=len(kept),clipped_triangles=len(appended),output_triangles=len(kept)+len(appended))
    return kept+appended,report
