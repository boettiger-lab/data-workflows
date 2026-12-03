"""Check a PMTiles v3 header and metadata over HTTP range reads (stdlib only; the datasets image has no
pmtiles tool): max zoom 14, one layer nwi-v2 carrying _cng_fid (#1111).  pmtiles_check.py <url>"""
import gzip, json, struct, sys, urllib.request
url = sys.argv[1]
def get(off, n):
    r = urllib.request.Request(url, headers={"Range": f"bytes={off}-{off + n - 1}"})
    return urllib.request.urlopen(r, timeout=60).read()
h = get(0, 127)
assert h[:7] == b"PMTiles" and h[7] == 3, h[:8]
moff, mlen = struct.unpack_from("<QQ", h, 24)
ntiles = struct.unpack_from("<Q", h, 72)[0]
comp, minz, maxz = h[97], h[100], h[101]
m = get(moff, mlen)
m = json.loads(gzip.decompress(m) if comp == 2 else m)
layers = {l["id"]: sorted(l.get("fields", {})) for l in m.get("vector_layers", [])}
print(f"zoom {minz}-{maxz}, {ntiles:,} tiles, layers {layers}")
assert maxz == 14 and set(layers) == {"nwi-v2"} and "_cng_fid" in layers["nwi-v2"], "unexpected header"
