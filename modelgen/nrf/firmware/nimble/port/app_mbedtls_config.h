/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * The little of Mbed TLS that LE Secure Connections needs: AES-128, AES-CMAC and
 * Diffie-Hellman on P-256. In software; the radio's own encryption of packets is
 * done by the chip's CCM block and does not pass through here.
 */
#ifndef APP_MBEDTLS_CONFIG_H
#define APP_MBEDTLS_CONFIG_H

#define MBEDTLS_HAVE_ASM

#define MBEDTLS_AES_C
#define MBEDTLS_AES_ROM_TABLES
#define MBEDTLS_AES_FEWER_TABLES
#define MBEDTLS_CIPHER_C
#define MBEDTLS_CMAC_C

#define MBEDTLS_BIGNUM_C
#define MBEDTLS_ECP_C
#define MBEDTLS_ECDH_C
#define MBEDTLS_ECP_DP_SECP256R1_ENABLED
#define MBEDTLS_ECP_NIST_OPTIM
#define MBEDTLS_ECP_WINDOW_SIZE         4
#define MBEDTLS_ECP_FIXED_POINT_OPTIM   1

#endif
