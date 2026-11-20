#pragma once

#include <stdint.h>

/* Read and write the guest CellGameDataSystemFileParam in PARAM.SFO. */
int nfs_game_data_metadata(const char *directory, uint8_t *param, int write_file);
int32_t nfs_game_data_size(const char *directory);
