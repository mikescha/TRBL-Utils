import numpy as np
import pandas as pd

df = pd.read_csv(".\\output\\trbl_site_metadata.csv")
df["year"] = df["site"].astype(str).str.extract(r"^(\d{4})")[0]

results = []
R = 6_371_000  # Earth radius in meters

for year, group in df.dropna(subset=["year", "latitude", "longitude"]).groupby("year"):
    group = group.reset_index(drop=True)
    if len(group) < 2:
        continue

    lat = np.radians(group["latitude"].to_numpy())
    lon = np.radians(group["longitude"].to_numpy())

    dlat = lat[:, None] - lat[None, :]
    dlon = lon[:, None] - lon[None, :]
    a = (
        np.sin(dlat / 2) ** 2
        + np.cos(lat[:, None]) * np.cos(lat[None, :]) * np.sin(dlon / 2) ** 2
    )
    dist_matrix = 2 * R * np.arcsin(np.sqrt(a))

    i, j = np.where((np.triu(np.ones_like(dist_matrix, dtype=bool), k=1)) & (dist_matrix <= 1000))
    for idx1, idx2 in zip(i, j):
        results.append({
            "year": int(year),
            "id_1": group.loc[idx1, "id"],
            "site_1": group.loc[idx1, "site"],
            "id_2": group.loc[idx2, "id"],
            "site_2": group.loc[idx2, "site"],
            "distance_m": round(float(dist_matrix[idx1, idx2]), 2),
        })

res_df = pd.DataFrame(results).sort_values(["year", "distance_m"])
res_df.to_csv(".\\output\\same_year_nearby_pairs.csv", index=False)