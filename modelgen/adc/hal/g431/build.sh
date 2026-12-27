#!/bin/sh
# build.sh <HAL dir> <out.elf>: build main.c with ST's unmodified HAL and CMSIS files from <HAL dir>.
set -e
H="$1"; OUT="$2"; D=$(dirname "$0")
HD=$H/stm32g4xx_hal_driver/Src
arm-none-eabi-gcc -mcpu=cortex-m4 -mthumb -Os -ffunction-sections -fdata-sections -DSTM32G431xx -DUSE_HAL_DRIVER \
  -I"$D" -I$H/stm32g4xx_hal_driver/Inc -I$H/cmsis_device_g4/Include -I$H/cmsis_core/CMSIS/Core/Include \
  "$D/main.c" $HD/stm32g4xx_hal.c $HD/stm32g4xx_hal_adc.c $HD/stm32g4xx_hal_adc_ex.c $HD/stm32g4xx_hal_dma.c \
  $HD/stm32g4xx_hal_dma_ex.c $HD/stm32g4xx_hal_cortex.c $HD/stm32g4xx_hal_gpio.c $HD/stm32g4xx_hal_rcc.c \
  $HD/stm32g4xx_hal_pwr_ex.c \
  $H/cmsis_device_g4/Source/Templates/system_stm32g4xx.c $H/cmsis_device_g4/Source/Templates/gcc/startup_stm32g431xx.s \
  -T"$D/link.ld" -Wl,--gc-sections -specs=nano.specs -specs=nosys.specs -o "$OUT"
