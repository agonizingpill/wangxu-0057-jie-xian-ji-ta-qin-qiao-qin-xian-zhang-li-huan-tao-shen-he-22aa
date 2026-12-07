"""Synthetic bridge measurements and sealed shop sets."""


def seed(conn):
    with conn.cursor() as cursor:
        cursor.executemany("INSERT INTO instruments VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",[
            ("GT-101",638,"fixed",2.2),("GT-102",700,"fixed",2.2),("GT-103",638,"floating",2.2),
        ])
        cursor.executemany("INSERT INTO sets(code,package_ref,gauge_index,alloy_index,bridge_type) "
                           "VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",[
            ("KIT-16","PKG-016",11,.55,"fixed"),("KIT-17","PKG-017",12,.55,"fixed"),
            ("KIT-18","PKG-018",11,.55,"floating"),
        ])
        points=[]
        # Three independent fixed-bridge components (no shared guitar or string
        # batch between them) so a leakage-free blind partition is available.
        instruments=("GT-201","GT-202","GT-203")
        kit_groups=(("KIT-B1","KIT-B2"),("KIT-B3","KIT-B4"),("KIT-B5","KIT-B6","KIT-B7"))
        group_sizes=(20,16,12)
        index=0
        for group,(size,instrument,kits) in enumerate(zip(group_sizes,instruments,kit_groups,strict=True)):
            for offset in range(size):
                # Short periods make every feature value recur across groups, so
                # any blind group stays inside the fit corpus's observed range.
                scale=608+(index%5)*10
                gauge=8+(index%8)*.5
                alloy=(index%4)/3
                action=1.6+(index%6)*.1
                tension=173+8*gauge+55*alloy+.25*(scale-600)
                outcome=action+.039*gauge+.22*alloy+.002*(scale-600)
                kit=kits[index%len(kits)]
                points.append((f"BENCH-{index:02}","fixed",scale,gauge,alloy,action,tension,
                               outcome,instrument,kit))
                index+=1
        cursor.executemany(
            "INSERT INTO bench_histories(code,bridge_type,scale_mm,gauge_index,alloy_index,"
            "baseline_action,tension,action,instrument_code,kit_code) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            points,
        )
